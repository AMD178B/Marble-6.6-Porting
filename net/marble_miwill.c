// SPDX-License-Identifier: GPL-2.0-only
/* Single-device Marble MiWiLL compatibility implementation.
 * Explicit options are required to activate a session. No changes to lower
 * flags, addresses, routes, MTUs, RX handlers, firmware or firewall rules.
 */
#define MF_MIWILL 1
#define MF_PERIOD (30 * HZ)
#define MF_EVENT 3
#define MF_ATTR 9
#include "marble_flow.h"
#include <linux/etherdevice.h>
#include <linux/rtnetlink.h>
#include <linux/if_arp.h>

#define MW_PROTO 0xeee1
#define MW_RED 0x11
#define MW_PASS 0x1e
#define MW_MGMT 0x1f
#define MW_MTU (ETH_DATA_LEN - 8)
#define MW_WINDOW max_t(unsigned long, 1, HZ / 4)

struct mw_header {
	u8 mode, subtype;
	__be16 sequence;
	u8 sender[2];
	__be16 payload;
} __packed;
static_assert(sizeof(struct mw_header) == 8);

struct mw_state {
	struct net_device *lower[2];
	struct packet_type tap[2];
	unsigned long *seen[4];
	unsigned long tick;
	unsigned int slot;
	u8 gateway[ETH_ALEN];
	u8 missed;
	__be32 address;
	atomic_t data_seq, cmd_seq;
	atomic_t owner;
	bool active, exiting;
};

static struct mw_state mw;
static DEFINE_SPINLOCK(mw_lock);
static struct net_device *mw_dev;
static void mw_probe(struct work_struct *);
static DECLARE_DELAYED_WORK(mw_heartbeat, mw_probe);
static void mw_cleanup(struct work_struct *);
static DECLARE_WORK(mw_reap, mw_cleanup);

/* Four time buckets, aged lazily so an idle link needs no dedup timer. */
static bool mw_duplicate(u16 seq)
{
	unsigned long now = jiffies;
	unsigned int i;
	bool duplicate = false;

	spin_lock_bh(&mw_lock);
	for (i = 0; i < ARRAY_SIZE(mw.seen) &&
	     time_after_eq(now, mw.tick + MW_WINDOW); ++i) {
		mw.tick += MW_WINDOW;
		mw.slot = (mw.slot + 1) & 3;
		bitmap_zero(mw.seen[mw.slot], 65536);
	}
	if (i == ARRAY_SIZE(mw.seen))
		mw.tick = now;
	for (i = 0; i < ARRAY_SIZE(mw.seen); ++i) {
		if (test_bit(seq, mw.seen[i])) {
			duplicate = true;
			goto done;
		}
	}
	__set_bit(seq, mw.seen[mw.slot]);
done:
	spin_unlock_bh(&mw_lock);
	return duplicate;
}

static void mw_event(int attr, const void *data, int len)
{
	if (mf_multicast(3, attr, data, len, GFP_ATOMIC))
		atomic64_inc(&mf_errors);
}

static int mw_receive(struct sk_buff *skb, struct net_device *lower,
		      struct packet_type *pt, struct net_device *orig)
{
	struct mw_header hdr;
	struct ethhdr *eth;
	u8 reason = 2;
	__be32 addr;

	if (!READ_ONCE(mw.active) || skb->pkt_type == PACKET_OTHERHOST ||
	    !skb_mac_header_was_set(skb) || skb->mac_len != ETH_HLEN ||
	    skb_headroom(skb) < ETH_HLEN || skb_mac_header(skb) != skb->data - ETH_HLEN ||
	    !ether_addr_equal(eth_hdr(skb)->h_source, mw.gateway) ||
	    skb_copy_bits(skb, 0, &hdr, sizeof(hdr)))
		goto drop;
	if (hdr.mode == MW_MGMT) {
		if (hdr.payload != htons(MW_PROTO))
			goto drop;
		if (hdr.subtype == 2) {
			if (skb_copy_bits(skb, sizeof(hdr), &addr, sizeof(addr)))
				goto drop;
			spin_lock_bh(&mw_lock);
			mw.address = addr;
			mw.missed = 0;
			spin_unlock_bh(&mw_lock);
			mw_event(7, &addr, sizeof(addr));
		} else if (hdr.subtype == 3) {
			mw_event(8, &reason, sizeof(reason));
		} else {
			goto drop;
		}
		goto consumed;
	}
	if (hdr.mode != MW_RED && hdr.mode != MW_PASS)
		goto drop;
	if (hdr.payload != htons(ETH_P_IP) && hdr.payload != htons(ETH_P_IPV6) &&
	    hdr.payload != htons(ETH_P_ARP))
		goto drop;
	if (skb->len <= sizeof(hdr) ||
	    skb->len - sizeof(hdr) > READ_ONCE(mw_dev->mtu))
		goto drop;
	if (hdr.mode == MW_RED && mw_duplicate(ntohs(hdr.sequence)))
		goto consumed;
	skb = skb_share_check(skb, GFP_ATOMIC);
	if (!skb)
		return NET_RX_DROP;
	/* The new Ethernet header replaces eight original payload bytes.
	 * Make the entire linear head private, including those bytes. */
	if (!pskb_may_pull(skb, sizeof(hdr)) || skb_cow(skb, ETH_HLEN))
		goto drop;
	skb_pull(skb, sizeof(hdr));
	skb_reset_network_header(skb);
	skb_reset_transport_header(skb);
	skb_set_mac_header(skb, -ETH_HLEN);
	eth = eth_hdr(skb);
	ether_addr_copy(eth->h_source, mw.gateway);
	ether_addr_copy(eth->h_dest, mw_dev->dev_addr);
	eth->h_proto = hdr.payload;
	skb->dev = mw_dev;
	skb->protocol = hdr.payload;
	skb_scrub_packet(skb, false);
	skb->mark |= BIT(24);
	skb->ip_summed = CHECKSUM_NONE;
	skb_clear_hash(skb);
	dev_sw_netstats_rx_add(mw_dev, skb->len);
	return netif_rx(skb);
consumed:
	consume_skb(skb);
	return NET_RX_SUCCESS;
drop:
	dev_core_stats_rx_dropped_inc(mw_dev);
	kfree_skb(skb);
	return NET_RX_DROP;
}

/* Build a fresh frame per lower port. Original bytes and checksums cannot
 * be changed by another port's driver. Called under queue, work or RTNL
 * ownership, never with mw_lock held across dev_queue_xmit().
 */
static bool mw_send(unsigned int i, const struct mw_header *header,
		    struct sk_buff *src, const void *mgmt, unsigned int len)
{
	struct net_device *lower = mw.lower[i];
	struct sk_buff *out;
	struct ethhdr *eth;
	unsigned int headroom;
	int ret;

	if (!lower || !netif_running(lower) || !netif_carrier_ok(lower) ||
	    len + sizeof(*header) > READ_ONCE(lower->mtu))
		return false;
	headroom = max_t(unsigned int, ETH_HLEN, LL_RESERVED_SPACE(lower));
	out = alloc_skb(headroom + sizeof(*header) + len +
			READ_ONCE(lower->needed_tailroom), GFP_ATOMIC);
	if (!out)
		return false;
	skb_reserve(out, headroom);
	skb_reset_network_header(out);
	skb_put_data(out, header, sizeof(*header));
	if (src) {
		if (skb_copy_bits(src, ETH_HLEN, skb_put(out, len), len)) {
			kfree_skb(out);
			return false;
		}
		out->mark = src->mark;
		out->priority = 7;
	} else {
		skb_put_data(out, mgmt, len);
	}
	eth = skb_push(out, ETH_HLEN);
	skb_reset_mac_header(out);
	ether_addr_copy(eth->h_source, lower->dev_addr);
	ether_addr_copy(eth->h_dest, mw.gateway);
	eth->h_proto = htons(MW_PROTO);
	out->protocol = eth->h_proto;
	out->dev = lower;
	ret = dev_queue_xmit(out);
	return net_xmit_eval(ret) == 0;
}

static netdev_tx_t mw_transmit(struct sk_buff *skb, struct net_device *dev)
{
	bool pass = (skb->mark & 0x0ce00000) == 0x08000000;
	struct mw_header hdr = { .mode = pass ? MW_PASS : MW_RED };
	bool delivered;
	unsigned int len;

	if (!READ_ONCE(mw.active) || skb->len <= ETH_HLEN ||
	    skb->len > READ_ONCE(dev->mtu) + ETH_HLEN ||
	    skb_copy_bits(skb, 12, &hdr.payload, 2) ||
	    (hdr.payload != htons(ETH_P_IP) && hdr.payload != htons(ETH_P_IPV6) &&
	     hdr.payload != htons(ETH_P_ARP)) ||
	    (skb->ip_summed == CHECKSUM_PARTIAL && skb_checksum_help(skb)))
		goto drop;
	len = skb->len - ETH_HLEN;
	if (!pass)
		hdr.sequence = htons((u16)(atomic_inc_return(&mw.data_seq) - 1));
	memcpy(hdr.sender, dev->dev_addr + 4, sizeof(hdr.sender));
	delivered = mw_send(0, &hdr, skb, NULL, len);
	if (!pass || !delivered)
		delivered |= mw_send(1, &hdr, skb, NULL, len);
	if (!delivered)
		goto drop;
	dev_sw_netstats_tx_add(dev, 1, skb->len);
	dev_consume_skb_any(skb);
	return NETDEV_TX_OK;
drop:
	dev_core_stats_tx_dropped_inc(dev);
	dev_kfree_skb_any(skb);
	return NETDEV_TX_OK;
}

static void mw_management(bool reset)
{
	struct mw_header hdr = { .mode = MW_MGMT, .subtype = reset ? 3 : 1,
				 .payload = htons(MW_PROTO) };
	u8 data[2 * ETH_ALEN] = {};
	unsigned int len = reset ? sizeof(mw.address) : sizeof(data);
	unsigned int i;

	hdr.sequence = htons((u16)atomic_inc_return(&mw.cmd_seq));
	memcpy(hdr.sender, mw_dev->dev_addr + 4, sizeof(hdr.sender));
	if (reset) {
		memcpy(data, &mw.address, sizeof(mw.address));
	} else {
		for (i = 0; i < ARRAY_SIZE(mw.lower); i++)
			if (mw.lower[i])
				ether_addr_copy(data + i * ETH_ALEN, mw.lower[i]->dev_addr);
	}
	if (!mw_send(0, &hdr, NULL, data, len))
		mw_send(1, &hdr, NULL, data, len);
}

static void mw_probe(struct work_struct *w)
{
	u8 reason = 1;
	bool timeout;

	if (!READ_ONCE(mw.active))
		return;
	spin_lock_bh(&mw_lock);
	timeout = mw.missed >= 3;
	if (!timeout)
		mw.missed++;
	spin_unlock_bh(&mw_lock);
	if (timeout)
		mw_event(8, &reason, sizeof(reason));
	mw_management(false);
	if (READ_ONCE(mw.active))
		queue_delayed_work(system_freezable_wq, &mw_heartbeat, 10 * HZ);
}

static int mw_open(struct net_device *dev)
{
	unsigned int i;

	if (!atomic_read(&mw.owner) || (!mw.lower[0] && !mw.lower[1]))
		return -ENOLINK;
	mw.missed = 0;
	mw.address = 0;
	mw.tick = jiffies;
	mw.slot = 0;
	atomic_set(&mw.data_seq, 0);
	atomic_set(&mw.cmd_seq, 0);
	for (i = 0; i < ARRAY_SIZE(mw.seen); i++)
		bitmap_zero(mw.seen[i], 65536);
	for (i = 0; i < ARRAY_SIZE(mw.lower); ++i) {
		if (!mw.lower[i])
			continue;
		mw.tap[i].type = htons(MW_PROTO);
		mw.tap[i].dev = mw.lower[i];
		mw.tap[i].func = mw_receive;
		dev_add_pack(&mw.tap[i]);
	}
	WRITE_ONCE(mw.active, true);
	netif_carrier_on(dev);
	netif_start_queue(dev);
	queue_delayed_work(system_freezable_wq, &mw_heartbeat, 2 * HZ);
	return 0;
}

static void mw_drop_ports(void)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(mw.lower); ++i) {
		if (mw.lower[i]) {
			dev_put(mw.lower[i]);
			mw.lower[i] = NULL;
			mw.tap[i].dev = NULL;
		}
	}
	atomic_set(&mw.owner, 0);
}

static int mw_stop(struct net_device *dev)
{
	unsigned int i;

	WRITE_ONCE(mw.active, false);
	netif_carrier_off(dev);
	netif_tx_disable(dev);
	cancel_delayed_work_sync(&mw_heartbeat);
	for (i = 0; i < ARRAY_SIZE(mw.lower); ++i)
		if (mw.lower[i])
			dev_remove_pack(&mw.tap[i]);
	mw_management(true);
	mw_drop_ports();
	return 0;
}

static const struct net_device_ops mw_ops = {
	.ndo_open = mw_open,
	.ndo_stop = mw_stop,
	.ndo_start_xmit = mw_transmit,
	.ndo_get_stats64 = dev_get_tstats64,
	.ndo_validate_addr = eth_validate_addr,
};

static void mw_setup(struct net_device *dev)
{
	ether_setup(dev);
	dev->netdev_ops = &mw_ops;
	dev->pcpu_stat_type = NETDEV_PCPU_STAT_TSTATS;
	dev->features |= NETIF_F_NETNS_LOCAL;
	dev->mtu = MW_MTU;
	dev->max_mtu = MW_MTU;
	eth_hw_addr_random(dev);
	netif_carrier_off(dev);
}

static int mw_lower_event(struct notifier_block *nb, unsigned long event, void *data)
{
	struct net_device *dev = netdev_notifier_info_to_dev(data);
	u8 reason = 2;

	if (event == NETDEV_UNREGISTER && READ_ONCE(mw.active) &&
	    (dev == mw.lower[0] || dev == mw.lower[1])) {
		dev_close(mw_dev);
		mw_event(8, &reason, sizeof(reason));
	}
	return NOTIFY_DONE;
}

static struct notifier_block mw_netdev = {
	.notifier_call = mw_lower_event,
};

static void mw_cleanup(struct work_struct *w)
{
	rtnl_lock();
	if (!atomic_read(&mw.owner) && mw.active)
		dev_close(mw_dev);
	rtnl_unlock();
}

static int mw_release(struct notifier_block *nb, unsigned long event, void *data)
{
	struct netlink_notify *n = data;

	if (event == NETLINK_URELEASE && n->protocol == NETLINK_GENERIC &&
	    net_eq(n->net, &init_net) && n->portid &&
	    atomic_cmpxchg(&mw.owner, n->portid, 0) == n->portid)
		schedule_work(&mw_reap);
	return NOTIFY_DONE;
}

static struct notifier_block mw_netlink = {
	.notifier_call = mw_release,
};

static const struct nla_policy mw_policy[10] = {
	[1] = { .type = NLA_NUL_STRING, .len = IFNAMSIZ - 1 },
	[2] = { .type = NLA_U8 },
	[3] = { .type = NLA_NUL_STRING, .len = IFNAMSIZ - 1 },
	[4] = NLA_POLICY_EXACT_LEN(ETH_ALEN),
	[5] = { .type = NLA_NUL_STRING, .len = IFNAMSIZ - 1 },
	[6] = { .type = NLA_NUL_STRING, .len = IFNAMSIZ - 1 },
	[7] = { .type = NLA_REJECT },
	[8] = { .type = NLA_REJECT },
	[9] = { .type = NLA_BINARY, .len = 8 + 4 * MF_APPS },
};

static int mw_name(struct nlattr *nla, char *name)
{
	int n;

	if (!nla)
		return -EINVAL;
	n = nla_strscpy(name, nla, IFNAMSIZ);
	return n < 0 || n + 1 != nla_len(nla) ? -EINVAL : 0;
}

static int mw_target(struct genl_info *info)
{
	char name[IFNAMSIZ];

	if (mw.exiting)
		return -ESHUTDOWN;
	if (mw_name(info->attrs[1], name) || strcmp(name, mw_dev->name))
		return -ENODEV;
	return 0;
}

static int mw_configure(struct sk_buff *skb, struct genl_info *info)
{
	struct nlattr **a = info->attrs;
	struct net_device *lower[2] = {};
	char mode[IFNAMSIZ], name[IFNAMSIZ];
	unsigned int i;
	int err;
	u8 enable;

	if (mf_unique(info, GENMASK(6, 1)) || !a[2] || nla_len(a[2]) != 1)
		return -EINVAL;
	enable = nla_get_u8(a[2]);
	if (enable > 1)
		return -EINVAL;
	rtnl_lock();
	err = mw_target(info);
	if (err)
		goto out;
	if (mw.active && atomic_read(&mw.owner) != info->snd_portid) {
		err = -EBUSY;
		goto out;
	}
	if (!enable) {
		dev_close(mw_dev);
		goto out;
	}
	if (mw_name(a[3], mode) || strcmp(mode, "redudancy")) {
		err = -EOPNOTSUPP;
		goto out;
	}
	if (!a[4] || nla_len(a[4]) != ETH_ALEN ||
	    !is_valid_ether_addr(nla_data(a[4]))) {
		err = -EINVAL;
		goto out;
	}
	for (i = 0; i < ARRAY_SIZE(lower); ++i) {
		if (!a[5 + i])
			continue;
		err = mw_name(a[5 + i], name);
		if (err)
			goto out;
		if (!name[0])
			continue;
		lower[i] = __dev_get_by_name(&init_net, name);
		if (!lower[i] || lower[i] == mw_dev || lower[i]->type != ARPHRD_ETHER ||
		    lower[i]->reg_state != NETREG_REGISTERED ||
		    lower[i]->mtu < mw_dev->mtu + 8 ||
		    !netif_running(lower[i]) ||
		    !is_valid_ether_addr(lower[i]->dev_addr)) {
			err = -ENOLINK;
			goto out;
		}
	}
	if (lower[0] == lower[1]) {
		err = -EINVAL;
		goto out;
	}
	if (mw.active) {
		if (mw.lower[0] != lower[0] || mw.lower[1] != lower[1] ||
		    !ether_addr_equal(mw.gateway, nla_data(a[4])))
			err = -EBUSY;
		goto out;
	}
	ether_addr_copy(mw.gateway, nla_data(a[4]));
	for (i = 0; i < ARRAY_SIZE(lower); ++i) {
		mw.lower[i] = lower[i];
		if (lower[i])
			dev_hold(lower[i]);
	}
	atomic_set(&mw.owner, info->snd_portid);
	err = dev_open(mw_dev, info->extack);
	if (err)
		mw_drop_ports();
out:
	rtnl_unlock();
	return err;
}

/* The legacy GET has no documented payload response. Verify the instance
 * and return an actual existence/operational status through the ACK. */
static int mw_status(struct sk_buff *skb, struct genl_info *info)
{
	int err;

	if (mf_unique(info, BIT(1)))
		return -EINVAL;
	rtnl_lock();
	err = mw_target(info);
	if (!err && (!mw.active || !netif_carrier_ok(mw_dev)))
		err = -ENOLINK;
	rtnl_unlock();
	return err;
}

static const struct genl_ops mw_commands[] = {
	{ .cmd = 1, .flags = GENL_ADMIN_PERM, .doit = mw_configure },
	{ .cmd = 2, .flags = GENL_ADMIN_PERM, .doit = mw_status },
	{ .cmd = 4, .flags = GENL_ADMIN_PERM, .doit = mf_command },
};

static const struct genl_multicast_group mw_events[] = {
	{ .name = "miwill_event", .flags = GENL_UNS_ADMIN_PERM },
};

static struct genl_family mf_family = {
	.name = "miwill_genl",
	.version = 1,
	.maxattr = 9,
	.policy = mw_policy,
	.ops = mw_commands,
	.n_ops = ARRAY_SIZE(mw_commands),
	.mcgrps = mw_events,
	.n_mcgrps = ARRAY_SIZE(mw_events),
	.module = THIS_MODULE,
};

static int __init mw_init(void)
{
	unsigned int i;
	int err = -ENOMEM;

	for (i = 0; i < ARRAY_SIZE(mw.seen); ++i) {
		mw.seen[i] = bitmap_zalloc(65536, GFP_KERNEL);
		if (!mw.seen[i])
			goto maps;
	}
	mw_dev = alloc_netdev(0, "miw_oem0", NET_NAME_UNKNOWN, mw_setup);
	if (!mw_dev)
		goto maps;
	err = register_netdev(mw_dev);
	if (err)
		goto free;
	err = register_netdevice_notifier(&mw_netdev);
	if (err)
		goto dev;
	err = netlink_register_notifier(&mw_netlink);
	if (err)
		goto notifier;
	err = mf_init();
	if (!err)
		return 0;
	netlink_unregister_notifier(&mw_netlink);
notifier:
	unregister_netdevice_notifier(&mw_netdev);
dev:
	unregister_netdev(mw_dev);
free:
	free_netdev(mw_dev);
maps:
	while (i)
		bitmap_free(mw.seen[--i]);
	return err;
}

static void __exit mw_exit(void)
{
	unsigned int i;

	rtnl_lock();
	mw.exiting = true;
	dev_close(mw_dev);
	rtnl_unlock();
	netlink_unregister_notifier(&mw_netlink);
	cancel_work_sync(&mw_reap);
	unregister_netdevice_notifier(&mw_netdev);
	mf_exit();
	unregister_netdev(mw_dev);
	free_netdev(mw_dev);
	for (i = 0; i < ARRAY_SIZE(mw.seen); i++)
		bitmap_free(mw.seen[i]);
}

module_init(mw_init);
module_exit(mw_exit);
MODULE_LICENSE("GPL v2");
MODULE_DESCRIPTION("Marble MiWiLL redundant Ethernet and UID reporting");
