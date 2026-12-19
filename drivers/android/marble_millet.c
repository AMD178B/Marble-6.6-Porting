// SPDX-License-Identifier: GPL-2.0-only
/* LP64 Android process-freeze notifications for marble, built in only. */
#include <linux/cgroup.h>
#include <linux/filter.h>
#include <linux/freezer.h>
#include <linux/init.h>
#include <linux/kfifo.h>
#include <linux/netfilter_ipv4.h>
#include <linux/netfilter_ipv6.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/workqueue.h>
#include <net/ipv6.h>
#include <net/tcp.h>
#include <net/inet6_hashtables.h>
#include <net/netlink.h>
#include <net/sock.h>
#include <trace/hooks/signal.h>
#include "binder_internal.h"
#include <trace/hooks/binder.h>
#include "millet_wire.h"

static_assert(sizeof(struct ml_request32) == 48);
static_assert(offsetof(struct ml_request32, arg) == 40);
static_assert(sizeof(struct ml_request) == 80);
static_assert(offsetof(struct ml_request, arg) == 72);
static_assert(sizeof(struct ml_event) == 144);
static_assert(offsetof(struct ml_event, sig.pid) == 120);
static_assert(offsetof(struct ml_event, stat.reason) == 120);
static_assert(offsetof(struct ml_event, tx.code) == 140);
static_assert(ML_PROTO < MAX_LINKS);

struct ml_peer {
	struct sock *sk;
	u64 generation;
};
struct ml_packet {
	struct ml_event event;
	u64 generation;
};
static DEFINE_SPINLOCK(ml_lock);
static struct ml_peer peers[ML_HS + 1];
static struct ml_watches watches;
static DEFINE_KFIFO(pending, struct ml_packet, 256);
static struct sock *endpoint;
static atomic64_t sent[ML_HS + 1], dropped, rejected;
static atomic64_t reject_header, reject_compat, reject_length, reject_validation, reject_full;
static struct mutex *procs_mutex;
static struct hlist_head *procs;
static void ml_drain(struct work_struct *work);
static DECLARE_WORK(ml_work, ml_drain);

/* Only value snapshots go into the FIFO. */
static bool ml_queue_locked(struct ml_event *e)
{
	struct timespec64 ts;
	struct ml_peer *p = &peers[ml_monitor(e->owner)];
	struct ml_packet pkt;

	lockdep_assert_held(&ml_lock);
	if (!p->sk)
		return false;
	ktime_get_ts64(&ts);
	e->monitor = ml_monitor(e->owner);
	e->src = ML_KERNEL;
	e->dst = ML_USER;
	e->sec = ts.tv_sec;
	e->nsec = ts.tv_nsec;
	pkt.event = *e;
	pkt.generation = p->generation;
	if (!kfifo_put(&pending, pkt)) {
		atomic64_inc(&dropped);
		return false;
	}
	schedule_work(&ml_work);
	return true;
}

static void ml_notify(struct ml_event *e)
{
	unsigned long flags;

	spin_lock_irqsave(&ml_lock, flags);
	ml_queue_locked(e);
	spin_unlock_irqrestore(&ml_lock, flags);
}

/* Keep the authenticated socket, not a reusable numeric port. Transport
 * consumes this extra reference on both success and error (timeo == 0).
 */
static int ml_send(struct sock *to, const struct ml_event *event)
{
	struct sk_buff *skb;
	struct nlmsghdr *h;
	long timeo = 0;
	int ret = -ENOMEM;

	skb = nlmsg_new(sizeof(*event), GFP_KERNEL);
	if (!skb)
		goto put;
	h = nlmsg_put(skb, 0, 0, 0, sizeof(*event), 0);
	if (!h)
		goto free;
	memcpy(nlmsg_data(h), event, sizeof(*event));
	NETLINK_CB(skb).dst_group = 0;
	NETLINK_CB(skb).portid = 0;
	ret = -ECONNREFUSED;
	if (sock_flag(to, SOCK_DEAD) || sk_filter(to, skb))
		goto free;
	ret = netlink_attachskb(to, skb, &timeo, endpoint);
	if (ret)
		return ret;
	return netlink_sendskb(to, skb);
free:
	kfree_skb(skb);
put:
	sock_put(to);
	return ret;
}

static void ml_drain(struct work_struct *work)
{
	struct ml_packet pkt;
	struct ml_peer *p;
	struct sock *to;
	unsigned long flags;

	for (;;) {
		spin_lock_irqsave(&ml_lock, flags);
		if (!kfifo_get(&pending, &pkt)) {
			spin_unlock_irqrestore(&ml_lock, flags);
			break;
		}
		p = &peers[pkt.event.monitor];
		to = p->generation == pkt.generation ? p->sk : NULL;
		if (to)
			sock_hold(to);
		spin_unlock_irqrestore(&ml_lock, flags);
		if (!to || ml_send(to, &pkt.event) < 0)
			atomic64_inc(&dropped);
		else
			atomic64_inc(&sent[pkt.event.owner]);
		cond_resched();
	}
}

static void ml_release(struct sock *sk, unsigned long *groups)
{
	unsigned long flags;
	int i, refs = 0;

	spin_lock_irqsave(&ml_lock, flags);
	for (i = 1; i <= ML_HS; i++) {
		if (peers[i].sk != sk)
			continue;
		peers[i].sk = NULL;
		peers[i].generation++;
		refs++;
		if (i == ML_PKG)
			ml_watch(&watches, ML_CLEAR, 0);
	}
	spin_unlock_irqrestore(&ml_lock, flags);
	while (refs--)
		sock_put(sk);
}

static bool ml_frozen(struct task_struct *t)
{
	bool frozen;

	if (t->flags & PF_KTHREAD)
		return false;
	rcu_read_lock();
	frozen = freezing(t) || (READ_ONCE(t->__state) & TASK_FROZEN) ||
		 test_bit(CGRP_FREEZE, &task_dfl_cgroup(t)->flags) ||
		 cgroup_task_frozen(t);
	rcu_read_unlock();
	return frozen;
}

static void ml_signal(void *unused, int sig, struct task_struct *from,
		      struct task_struct *dst)
{
	struct ml_event e = { .owner = ML_SIG, .type = ML_UP };

	if (!READ_ONCE(peers[ML_SIG].sk) ||
	    (sig != SIGKILL && sig != SIGTERM && sig != SIGABRT && sig != SIGQUIT))
		return;
	if (ml_frozen(dst)) {
		e.uid = __kuid_val(task_uid(dst));
		e.sig.pid = task_tgid_nr(dst);
		e.pri[0] = sig;
		ml_notify(&e);
	}
}

static unsigned int ml_packet_in(void *priv, struct sk_buff *skb,
				 const struct nf_hook_state *state)
{
	struct ml_event e = { .owner = ML_PKG, .type = ML_UP };
	struct sock *sk;
	struct tcphdr buf, *th;
	struct net *net = state->net;
	struct inet_hashinfo *hash = net->ipv4.tcp_death_row.hashinfo;
	unsigned long flags;
	unsigned int off = 0;
	unsigned short frag = 0;
	int i;

	if (!READ_ONCE(watches.count))
		return NF_ACCEPT;
	/* At LOCAL_IN early demux is optional. On loopback skb->sk can
	 * still identify the sender. Resolve the receiving tuple without
	 * stealing skb ownership or consuming a listener / TIME_WAIT ref.
	 */
	if (state->pf == NFPROTO_IPV4) {
		if (ip_hdr(skb)->protocol != IPPROTO_TCP)
			return NF_ACCEPT;
		off = skb_network_offset(skb) + ip_hdrlen(skb);
	} else if (ipv6_find_hdr(skb, &off, -1, &frag, NULL) != IPPROTO_TCP || frag) {
		return NF_ACCEPT;
	}
	th = skb_header_pointer(skb, off, sizeof(buf), &buf);
	if (!th || th->doff < 5 || th->doff * 4 > skb->len - off)
		return NF_ACCEPT;
	if (state->pf == NFPROTO_IPV4) {
		const struct iphdr *ip = ip_hdr(skb);

		sk = __inet_lookup_established(net, hash, ip->saddr, th->source,
					       ip->daddr, ntohs(th->dest),
					       inet_iif(skb), inet_sdif(skb));
	} else {
		const struct ipv6hdr *ip = ipv6_hdr(skb);

		sk = __inet6_lookup_established(net, hash, &ip->saddr, th->source,
						&ip->daddr, ntohs(th->dest),
						inet6_iif(skb), inet6_sdif(skb));
	}
	if (!sk)
		return NF_ACCEPT;
	if (sk_fullsock(sk))
		e.uid = __kuid_val(sock_i_uid(sk));
	sock_gen_put(sk);
	if (e.uid < 10000)
		return NF_ACCEPT;
	e.pkg.uid = e.uid;
	spin_lock_irqsave(&ml_lock, flags);
	for (i = 0; i < ML_SLOTS; i++) {
		if (watches.slots[i] != e.uid)
			continue;
		if (ml_queue_locked(&e))
			ml_watch(&watches, ML_DEL, e.uid);
		break;
	}
	spin_unlock_irqrestore(&ml_lock, flags);
	return NF_ACCEPT;
}

static const struct nf_hook_ops ml_nf[] = {
	{ .hook = ml_packet_in, .pf = NFPROTO_IPV4, .hooknum = NF_INET_LOCAL_IN,
	  .priority = NF_IP_PRI_SELINUX_LAST + 1 },
	{ .hook = ml_packet_in, .pf = NFPROTO_IPV6, .hooknum = NF_INET_LOCAL_IN,
	  .priority = NF_IP6_PRI_SELINUX_LAST + 1 },
};

static void ml_preset(void *data, struct hlist_head *head, struct mutex *lock,
		      struct binder_proc *proc)
{
	/* Both pointers refer to binder.c static globals, not the opening proc. */
	WRITE_ONCE(procs, head);
	smp_store_release(&procs_mutex, lock);
}

static bool ml_queued(struct list_head *list)
{
	struct binder_work *w;

	list_for_each_entry(w, list, entry) {
		struct binder_transaction *t;
		bool busy;

		if (w->type != BINDER_WORK_TRANSACTION)
			continue;
		t = container_of(w, struct binder_transaction, work);
		spin_lock(&t->lock);
		busy = t->need_reply;
		spin_unlock(&t->lock);
		if (busy)
			return true;
	}
	return false;
}

static bool ml_busy(struct binder_proc *proc)
{
	struct rb_node *n;

	lockdep_assert_held(&proc->inner_lock);
	if (ml_queued(&proc->todo))
		return true;
	for (n = rb_first(&proc->threads); n; n = rb_next(n)) {
		struct binder_thread *th = rb_entry(n, struct binder_thread, rb_node);
		struct binder_transaction *t = th->transaction_stack;
		bool busy;

		if (th->is_dead)
			continue;
		if (ml_queued(&th->todo))
			return true;
		if (!t)
			continue;
		spin_lock(&t->lock);
		busy = t->to_thread == th && t->need_reply;
		spin_unlock(&t->lock);
		if (busy)
			return true;
	}
	return false;
}

static void ml_query(u32 uid)
{
	struct ml_event e = { .owner = ML_STAT, .type = ML_UP, .uid = uid };
	struct mutex *lock = smp_load_acquire(&procs_mutex);
	struct binder_proc *p;

	e.stat.pid = task_pid_nr(current);
	/* Before the first binder open no process has pending work. */
	if (lock) {
		mutex_lock(lock);
		hlist_for_each_entry(p, READ_ONCE(procs), proc_node) {
			if (__kuid_val(task_uid(p->tsk)) != uid)
				continue;
			spin_lock(&p->inner_lock);
			e.stat.reason = !p->is_dead && ml_busy(p);
			spin_unlock(&p->inner_lock);
			if (e.stat.reason)
				break;
		}
		mutex_unlock(lock);
	}
	ml_notify(&e);
}

static void ml_tx(struct task_struct *dst, struct task_struct *src, int tid,
		  u32 flags, u32 code, enum ml_kind kind)
{
	struct ml_event e = { .owner = ML_BINDER, .type = ML_UP };

	if (!READ_ONCE(peers[ML_BINDER].sk) || !dst || !src)
		return;
	e.uid = __kuid_val(task_uid(dst));
	if ((kind == ML_TRANS && (e.uid <= 10000 || src == dst)) ||
	    (kind == ML_REPLY && e.uid > 10000) ||
	    (kind == ML_WAIT && (e.uid > 10000 || src == dst)) ||
	    !ml_frozen(dst))
		return;
	e.pri[0] = kind;
	e.tx.uid = __kuid_val(task_uid(src));
	e.tx.pid = task_pid_nr(src);
	e.tx.tid = tid;
	e.tx.target = task_pid_nr(dst);
	e.tx.oneway = !!(flags & TF_ONE_WAY);
	e.tx.code = code;
	ml_notify(&e);
}

static void ml_reply(void *data, struct binder_proc *dst, struct binder_proc *src,
		     struct binder_thread *th, struct binder_transaction_data *tr)
{
	ml_tx(dst->tsk, src->tsk, th->pid, tr->flags, tr->code, ML_REPLY);
}

static void ml_trans(void *data, struct binder_proc *dst, struct binder_proc *src,
		     struct binder_thread *th, struct binder_transaction_data *tr)
{
	if (dst)
		ml_tx(dst->tsk, src->tsk, th->pid, tr->flags, tr->code, ML_TRANS);
}

static void ml_wait(void *data, bool do_proc_work, struct binder_thread *th,
		    struct binder_proc *proc)
{
	struct binder_transaction *t = th->transaction_stack;
	struct task_struct *dst = NULL;
	u32 flags, code;

	lockdep_assert_held(&proc->inner_lock);
	if (!t || th->is_dead || !READ_ONCE(peers[ML_BINDER].sk))
		return;
	spin_lock(&t->lock);
	if (t->to_proc && t->to_proc->tsk) {
		dst = t->to_proc->tsk;
		get_task_struct(dst);
	}
	flags = t->flags;
	code = t->code;
	spin_unlock(&t->lock);
	if (dst) {
		ml_tx(dst, proc->tsk, th->pid, flags, code, ML_WAIT);
		put_task_struct(dst);
	}
}

static void ml_space(void *data, size_t size, size_t *avail, int async, bool *fail)
{
	struct binder_alloc *a;
	struct binder_proc *p;

	if (!async || !READ_ONCE(peers[ML_BINDER].sk) ||
	    (*avail >= 131072 && size + sizeof(struct binder_buffer) <= *avail / 3))
		return;
	a = container_of(avail, struct binder_alloc, free_async_space);
	p = container_of(a, struct binder_proc, alloc);
	ml_tx(p->tsk, current, task_pid_nr(current), 0, 0, ML_WARN);
}


static void ml_input(struct sk_buff *skb)
{
	struct sock *from = NETLINK_CB(skb).sk, *old = NULL;
	struct ml_request r;
	struct ml_event e = {};
	struct nlmsghdr *h;
	unsigned long flags;
	struct ml_peer *p;

	if (!from || !NETLINK_CB(skb).portid ||
	    !uid_eq(current_euid(), NETLINK_CREDS(skb)->uid) ||
	    skb->len < NLMSG_HDRLEN)
		goto bad_header;
	h = nlmsg_hdr(skb);
	if (!nlmsg_ok(h, skb->len) || h->nlmsg_len != skb->len)
		goto bad_header;
	if (nlmsg_len(h) == sizeof(r)) {
		memcpy(&r, nlmsg_data(h), sizeof(r));
	} else if (nlmsg_len(h) == sizeof(struct ml_request32)) {
		struct ml_request32 cmd;

		memcpy(&cmd, nlmsg_data(h), sizeof(cmd));
		if (cmd.type != ML_DOWN)
			goto bad_compat;
		r = (struct ml_request) {
			.owner = cmd.owner, .type = cmd.type,
			.src = cmd.src, .dst = cmd.dst,
			.arg = cmd.arg, .uid = cmd.uid,
		};
	} else {
		goto bad_length;
	}
	if (!ml_valid(&r, sizeof(r), __kuid_val(NETLINK_CREDS(skb)->uid)))
		goto bad_validation;
	e.type = r.type == ML_LOOP ? ML_LOOP : ML_UP;
	e.owner = r.owner;
	if (r.type == ML_LOOP) {
		p = &peers[r.owner];
		spin_lock_irqsave(&ml_lock, flags);
		old = p->sk;
		sock_hold(from);
		p->sk = from;
		p->generation++;
		if (old != from && r.owner == ML_PKG)
			ml_watch(&watches, ML_CLEAR, 0);
		ml_queue_locked(&e);
		spin_unlock_irqrestore(&ml_lock, flags);
		if (old)
			sock_put(old);
	} else if (r.owner == ML_STAT) {
		ml_query(r.arg);
	} else if (r.owner == ML_PKG) {
		spin_lock_irqsave(&ml_lock, flags);
		if (!ml_watch(&watches, r.arg, r.uid) && r.arg == ML_ADD) {
			atomic64_inc(&reject_full);
			atomic64_inc(&rejected);
		}
		spin_unlock_irqrestore(&ml_lock, flags);
	} else {
		ml_notify(&e);
	}
	return;
bad_header:
	atomic64_inc(&reject_header);
	goto reject;
bad_compat:
	atomic64_inc(&reject_compat);
	goto reject;
bad_length:
	atomic64_inc(&reject_length);
	goto reject;
bad_validation:
	atomic64_inc(&reject_validation);
	goto reject;
reject:
	atomic64_inc(&rejected);
}

static int ml_version(struct seq_file *s, void *unused)
{
	seq_puts(s, "1\n");
	return 0;
}

static int ml_stats(struct seq_file *s, void *unused)
{
	int i;

	seq_printf(s, "proto=%d watches=%u dropped=%lld rejected=%lld\n",
		   ML_PROTO, READ_ONCE(watches.count), atomic64_read(&dropped),
		   atomic64_read(&rejected));
	for (i = 1; i <= ML_HS; i++)
		if (ml_monitor(i))
			seq_printf(s, "owner=%d monitor=%u online=%d sent=%lld\n",
				   i, ml_monitor(i), !!READ_ONCE(peers[ml_monitor(i)].sk),
				   atomic64_read(&sent[i]));
	seq_printf(s, "reject_header=%lld compat=%lld length=%lld validation=%lld full=%lld\n",
		   atomic64_read(&reject_header), atomic64_read(&reject_compat),
		   atomic64_read(&reject_length), atomic64_read(&reject_validation),
		   atomic64_read(&reject_full));
	return 0;
}

static int __init ml_init(void)
{
	struct netlink_kernel_cfg cfg = { .input = ml_input, .release = ml_release };
	struct proc_dir_entry *dir;
	int rc;

	rc = nf_register_net_hooks(&init_net, ml_nf, ARRAY_SIZE(ml_nf));
	if (rc)
		goto out;
	rc = register_trace_android_vh_binder_preset(ml_preset, NULL);
	if (rc)
		goto nf;
	rc = register_trace_android_vh_binder_trans(ml_trans, NULL);
	if (rc)
		goto preset;
	rc = register_trace_android_vh_binder_reply(ml_reply, NULL);
	if (rc)
		goto trans;
	rc = register_trace_android_vh_binder_wait_for_work(ml_wait, NULL);
	if (rc)
		goto reply;
	rc = register_trace_android_vh_binder_alloc_new_buf_locked(ml_space, NULL);
	if (rc)
		goto wait;
	rc = register_trace_android_vh_do_send_sig_info(ml_signal, NULL);
	if (rc)
		goto space;
	rc = -ENOMEM;
	dir = proc_mkdir("millet", NULL);
	if (!dir)
		goto signal;
	if (!proc_create_single("version", 0444, dir, ml_version) ||
	    !proc_create_single("millet_stat", 0440, dir, ml_stats))
		goto proc;
	/* Publish the endpoint last. Failure must not displace another owner. */
	endpoint = netlink_kernel_create(&init_net, ML_PROTO, &cfg);
	if (endpoint) {
		pr_info("marble_millet: ready proto=%d\n", ML_PROTO);
		return 0;
	}
	rc = -EADDRINUSE;
proc:
	remove_proc_subtree("millet", NULL);
signal:
	unregister_trace_android_vh_do_send_sig_info(ml_signal, NULL);
space:
	unregister_trace_android_vh_binder_alloc_new_buf_locked(ml_space, NULL);
wait:
	unregister_trace_android_vh_binder_wait_for_work(ml_wait, NULL);
reply:
	unregister_trace_android_vh_binder_reply(ml_reply, NULL);
trans:
	unregister_trace_android_vh_binder_trans(ml_trans, NULL);
preset:
	unregister_trace_android_vh_binder_preset(ml_preset, NULL);
nf:
	tracepoint_synchronize_unregister();
	nf_unregister_net_hooks(&init_net, ml_nf, ARRAY_SIZE(ml_nf));
	cancel_work_sync(&ml_work);
out:
	pr_err("marble_millet: initialization failed (%d)\n", rc);
	return rc;
}
late_initcall(ml_init);
