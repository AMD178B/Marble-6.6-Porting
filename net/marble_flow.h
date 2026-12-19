/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Marble v1 flow ABI. Each consumer owns independent hook state, subscription
 * table, cadence and multicast stream. No socket or skb escapes a hook.
 */
#ifndef MARBLE_FLOW_H
#define MARBLE_FLOW_H
#include <linux/module.h>
#include <linux/ip.h>
#include <linux/ipv6.h>
#include <linux/netfilter.h>
#include <linux/workqueue.h>
#include <net/netfilter/nf_socket.h>
#include <net/genetlink.h>
#include <net/ip.h>
#include <net/ipv6.h>
#include <asm/unaligned.h>

#define MF_APPS 64
#define MF_PAGE 48
#define MF_PER_APP 8
#define MF_PAGES 128

struct mf_flow {
	u8 protocol;
	u8 reserved;
	u16 family;
	u16 remote_port, local_port;
	u8 remote_addr[16], local_addr[16];
	u32 rx_packets, rx_bytes, tx_packets, tx_bytes;
};

struct mf_report {
	u16 version;
	u16 reserved;
	u32 uid;
	u16 count;
	u16 pad;
	struct mf_flow flows[MF_PAGE];
};

struct mf_page {
	struct list_head link;
	struct mf_report report;
};

struct mf_app {
	u32 uid;
	unsigned int pages;
	struct list_head queue;
};

static_assert(sizeof(struct mf_flow) == 56);
static_assert(offsetof(struct mf_report, flows) == 12);
static_assert(sizeof(struct mf_page) <= 4096);

static DEFINE_SPINLOCK(mf_lock);
static struct mf_app mf_apps[MF_APPS];
static unsigned int mf_count, mf_pages;
static u32 mf_owner;
static struct delayed_work mf_work;
static struct genl_family mf_family;
static atomic64_t mf_lost = ATOMIC64_INIT(0);
static atomic64_t mf_errors = ATOMIC64_INIT(0);

/* Root-only aggregate diagnostics. Never expose UID, IP or port values. */
static int mf_show_counter(char *buf, const struct kernel_param *kp)
{
	return sysfs_emit(buf, "%lld\n", atomic64_read(kp->arg));
}

static const struct kernel_param_ops mf_counter_ops = {
	.get = mf_show_counter,
};

module_param_cb(lost_packets, &mf_counter_ops, &mf_lost, 0400);
module_param_cb(event_errors, &mf_counter_ops, &mf_errors, 0400);

static int mf_multicast(u8 cmd, int attr, const void *payload, int len, gfp_t gfp)
{
	struct sk_buff *out;
	void *head;

	out = genlmsg_new(nla_total_size(len), gfp);
	if (!out)
		return -ENOMEM;
	head = genlmsg_put(out, 0, 0, &mf_family, 0, cmd);
	if (!head || nla_put(out, attr, len, payload)) {
		nlmsg_free(out);
		return -EMSGSIZE;
	}
	genlmsg_end(out, head);
	return genlmsg_multicast(&mf_family, out, 0, 0, gfp);
}

/* Detach closed batches under the same lock as the packet path. The work
 * item runs only after activity and is freezable. A packet after detach
 * starts another interval even if this worker is still sending.
 */
static void mf_report_work(struct work_struct *w)
{
	struct mf_page *p, *tmp;
	unsigned int i;
	LIST_HEAD(out);

	spin_lock_bh(&mf_lock);
	for (i = 0; i < mf_count; ++i) {
		list_splice_tail_init(&mf_apps[i].queue, &out);
		mf_apps[i].pages = 0;
	}
	mf_pages = 0;
	spin_unlock_bh(&mf_lock);
	list_for_each_entry_safe(p, tmp, &out, link) {
		int len = offsetof(struct mf_report, flows) +
			  p->report.count * sizeof(struct mf_flow);

		if (mf_multicast(MF_EVENT, MF_ATTR, &p->report, len, GFP_KERNEL))
			atomic64_inc(&mf_errors);
		list_del(&p->link);
		kfree(p);
	}
}

static void mf_remove(unsigned int i)
{
	struct mf_app *a = &mf_apps[i];
	struct mf_page *p, *tmp;

	list_for_each_entry_safe(p, tmp, &a->queue, link) {
		list_del(&p->link);
		kfree(p);
	}
	mf_pages -= a->pages;
	a->pages = 0;
	WRITE_ONCE(mf_count, mf_count - 1);
	if (i != mf_count) {
		a->uid = mf_apps[mf_count].uid;
		a->pages = mf_apps[mf_count].pages;
		list_splice_init(&mf_apps[mf_count].queue, &a->queue);
	}
	if (!mf_count)
		mf_owner = 0;
}

static int mf_release(struct notifier_block *nb, unsigned long event, void *data)
{
	struct netlink_notify *n = data;

	if (event != NETLINK_URELEASE || n->protocol != NETLINK_GENERIC ||
	    !net_eq(n->net, &init_net))
		return NOTIFY_DONE;
	spin_lock_bh(&mf_lock);
	if (mf_owner == n->portid)
		while (mf_count)
			mf_remove(mf_count - 1);
	spin_unlock_bh(&mf_lock);
	return NOTIFY_DONE;
}

static struct notifier_block mf_notifier = {
	.notifier_call = mf_release,
};

static int mf_unique(struct genl_info *info, unsigned long allowed)
{
	struct nlattr *nla;
	int remain;
	unsigned long seen = 0;

	if (!info->snd_portid || info->genlhdr->version != 1)
		return -EINVAL;
	nla_for_each_attr(nla, genlmsg_data(info->genlhdr),
			  genlmsg_len(info->genlhdr), remain) {
		unsigned int id = nla->nla_type;

		if (id >= BITS_PER_LONG || !(allowed & BIT(id)) ||
		    (seen & BIT(id)))
			return -EINVAL;
		seen |= BIT(id);
	}
	return remain ? -EINVAL : 0;
}

static int mf_command(struct sk_buff *skb, struct genl_info *info)
{
	const struct nlattr *attr = info->attrs[MF_ATTR];
	const u8 *data;
	u32 next[MF_APPS], count, used, i, j, uid;
	u16 op;
	int err = 0;

	if (mf_unique(info, BIT(MF_ATTR)) || !attr || nla_len(attr) < 8)
		return -EINVAL;
	data = nla_data(attr);
	op = get_unaligned_le16(data + 2);
	count = get_unaligned_le32(data + 4);
	if (get_unaligned_le16(data) != 1 || op < 1 || op > 3 ||
	    count > MF_APPS || nla_len(attr) != 8 + 4 * count ||
	    (!count && op != 3))
		return -EINVAL;
	spin_lock_bh(&mf_lock);
	if (mf_count && mf_owner != info->snd_portid) {
		err = -EBUSY;
		goto out;
	}
	used = op == 3 ? 0 : mf_count;
	for (i = 0; i < used; ++i)
		next[i] = mf_apps[i].uid;
	for (i = 0; i < count && op != 3; ++i) {
		uid = get_unaligned_le32(data + 8 + 4 * i);
		if (!uid_valid(make_kuid(&init_user_ns, uid))) {
			err = -EINVAL;
			goto out;
		}
		for (j = 0; j < used && next[j] != uid; ++j)
			;
		if (op == 2 && j != used)
			next[j] = next[--used];
		if (op == 1 && j == used) {
			if (used == MF_APPS) {
				err = -ENOSPC;
				goto out;
			}
			next[used++] = uid;
		}
	}
	/* Commit only after every input has passed. One operation per batch. */
	if (op == 1) {
		for (i = mf_count; i < used; ++i) {
			mf_apps[i].uid = next[i];
			mf_apps[i].pages = 0;
			INIT_LIST_HEAD(&mf_apps[i].queue);
		}
		mf_owner = info->snd_portid;
		WRITE_ONCE(mf_count, used);
	} else {
		for (i = mf_count; i--;) {
			for (j = 0; j < used && next[j] != mf_apps[i].uid; ++j)
				;
			if (j == used)
				mf_remove(i);
		}
	}
out:
	spin_unlock_bh(&mf_lock);
	return err;
}

static bool mf_local(__be32 ip)
{
	u32 v = ntohl(ip);

	return (v >> 24) == 10 || (v >> 24) == 127 ||
	       (v >> 20) == 0xac1 || (v >> 16) == 0xc0a8 ||
	       (v >> 16) == 0xa9fe || (v >> 28) == 14 || v == U32_MAX;
}

static bool mf_tuple(struct sk_buff *skb, u8 family, bool rx, struct mf_flow *f)
{
	struct { __be16 src, dst; } b, *ports;
	int off = skb_network_offset(skb);

	if (off < 0)
		return false;
	f->family = family;
	if (family == NFPROTO_IPV4) {
		struct iphdr ip, *h = skb_header_pointer(skb, off, sizeof(ip), &ip);

		if (!h || h->version != 4 || h->ihl < 5 ||
		    (h->frag_off & htons(IP_OFFSET)) ||
		    mf_local(rx ? h->saddr : h->daddr))
			return false;
		f->protocol = h->protocol;
		memcpy(f->remote_addr, rx ? &h->saddr : &h->daddr, 4);
		memcpy(f->local_addr, rx ? &h->daddr : &h->saddr, 4);
		off += h->ihl * 4;
	} else {
		struct ipv6hdr ip6, *h = skb_header_pointer(skb, off, sizeof(ip6), &ip6);

		if (!h || h->version != 6)
			return false;
		f->protocol = h->nexthdr;
		memcpy(f->remote_addr, rx ? &h->saddr : &h->daddr, 16);
		memcpy(f->local_addr, rx ? &h->daddr : &h->saddr, 16);
		off += sizeof(ip6);
	}
	if (f->protocol != IPPROTO_TCP && f->protocol != IPPROTO_UDP)
		return false;
	if (MF_MIWILL && rx && f->protocol == IPPROTO_UDP &&
	    !(skb->mark & BIT(24)))
		return false;
	ports = skb_header_pointer(skb, off, sizeof(b), &b);
	if (!ports)
		return false;
	f->remote_port = ntohs(rx ? ports->src : ports->dst);
	f->local_port = ntohs(rx ? ports->dst : ports->src);
	return true;
}

static struct mf_flow *mf_find(struct mf_app *a, const struct mf_flow *tuple)
{
	struct mf_flow *f;
	struct mf_page *p, *last = NULL;
	unsigned int i;

	list_for_each_entry(p, &a->queue, link) {
		last = p;
		for (i = 0; i < p->report.count; ++i) {
			f = &p->report.flows[i];
			if (f->protocol == tuple->protocol &&
			    f->family == tuple->family &&
			    f->remote_port == tuple->remote_port &&
			    !memcmp(f->remote_addr, tuple->remote_addr, 16))
				return f;
		}
	}
	if (!last || last->report.count == MF_PAGE) {
		if (a->pages == MF_PER_APP || mf_pages == MF_PAGES)
			return NULL;
		last = kzalloc(sizeof(*last), GFP_ATOMIC | __GFP_NOWARN);
		if (!last)
			return NULL;
		last->report.version = 1;
		last->report.uid = a->uid;
		list_add_tail(&last->link, &a->queue);
		a->pages++;
		if (!mf_pages++)
			mod_delayed_work(system_freezable_wq, &mf_work, MF_PERIOD);
	}
	f = &last->report.flows[last->report.count++];
	*f = *tuple;
	return f;
}

static unsigned int mf_packet(void *arg, struct sk_buff *skb,
			      const struct nf_hook_state *state)
{
	struct mf_flow tuple = {}, *f;
	bool rx = state->hook == NF_INET_LOCAL_IN;
	bool put = false;
	struct sock *sk;
	u32 uid;
	unsigned int i;

	if (!READ_ONCE(mf_count) || !mf_tuple(skb, state->pf, rx, &tuple))
		return NF_ACCEPT;
	sk = skb_to_full_sk(skb);
	if (!sk && rx && state->in) {
		sk = state->pf == NFPROTO_IPV4 ?
			nf_sk_lookup_slow_v4(state->net, skb, state->in) :
			nf_sk_lookup_slow_v6(state->net, skb, state->in);
		put = true;
	}
	if (!sk)
		return NF_ACCEPT;
	if (!sk_fullsock(sk) || !net_eq(sock_net(sk), &init_net))
		goto done;
	uid = __kuid_val(sock_i_uid(sk));
	spin_lock_bh(&mf_lock);
	for (i = 0; i < mf_count; ++i) {
		if (mf_apps[i].uid != uid)
			continue;
		f = mf_find(&mf_apps[i], &tuple);
		if (!f)
			atomic64_inc(&mf_lost);
		else if (rx) {
			f->rx_packets++;
			f->rx_bytes += skb->len;
		} else {
			f->tx_packets++;
			f->tx_bytes += skb->len;
		}
		break;
	}
	spin_unlock_bh(&mf_lock);
done:
	if (put)
		sock_gen_put(sk);
	return NF_ACCEPT;
}

#define MF_HOOK(fam, dir, pri) \
	{ .hook = mf_packet, .pf = fam, .hooknum = dir, .priority = pri }
static const struct nf_hook_ops mf_hooks[] = {
	MF_HOOK(NFPROTO_IPV4, NF_INET_LOCAL_IN, 1),
	MF_HOOK(NFPROTO_IPV4, NF_INET_LOCAL_OUT, -1),
	MF_HOOK(NFPROTO_IPV6, NF_INET_LOCAL_IN, 1),
	MF_HOOK(NFPROTO_IPV6, NF_INET_LOCAL_OUT, -1),
};

static int __init mf_init(void)
{
	int err;

	INIT_DELAYED_WORK(&mf_work, mf_report_work);
	err = netlink_register_notifier(&mf_notifier);
	if (err)
		return err;
	err = nf_register_net_hooks(&init_net, mf_hooks, ARRAY_SIZE(mf_hooks));
	if (err)
		goto notifier;
	err = genl_register_family(&mf_family);
	if (!err)
		return 0;
	nf_unregister_net_hooks(&init_net, mf_hooks, ARRAY_SIZE(mf_hooks));
	synchronize_net();
notifier:
	netlink_unregister_notifier(&mf_notifier);
	return err;
}

static void __exit mf_exit(void)
{
	nf_unregister_net_hooks(&init_net, mf_hooks, ARRAY_SIZE(mf_hooks));
	synchronize_net();
	cancel_delayed_work_sync(&mf_work);
	genl_unregister_family(&mf_family);
	netlink_unregister_notifier(&mf_notifier);
	spin_lock_bh(&mf_lock);
	while (mf_count)
		mf_remove(mf_count - 1);
	spin_unlock_bh(&mf_lock);
}
#endif
