/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MARBLE_MILLET_WIRE_H
#define MARBLE_MILLET_WIRE_H
#include <linux/types.h>

#define ML_PROTO 31
#define ML_USER 0xabcddcbaULL
#define ML_KERNEL 0x12341234ULL
#define ML_SLOTS 64
enum ml_owner { ML_SIG = 1, ML_BINDER, ML_STAT, ML_MEM, ML_PKG, ML_HS };
enum ml_msg { ML_LOOP = 1, ML_UP, ML_DOWN };
enum ml_kind { ML_WARN, ML_REPLY, ML_TRANS, ML_WAIT };
enum ml_cmd { ML_ADD = 1, ML_DEL, ML_CLEAR };

/* The ROM ships an ILP32 command library but only an LP64 event daemon. */
struct ml_request32 {
	__u32 owner, type, src, dst, pri[6], arg, uid;
};

struct ml_request {
	__u32 owner, type;
	__u64 src, dst, pri[6];
	__u32 arg, uid;
};

/* Legacy opaque task slots must never carry live addresses. */
struct ml_event {
	__u32 owner, monitor, type, pad;
	__u64 src, dst;
	__u32 uid, reserved;
	__u64 sec, nsec, pri[6];
	union {
		struct { __u64 zero[2]; __u32 pid, reason; } sig;
		struct { __u64 zero; __u32 pid, tid, reason; } stat;
		struct { __u32 uid, pid; } pkg;
		struct {
			__u64 zero[2];
			__u32 uid, pid, tid, target, oneway, code;
		} tx;
	};
};

static inline unsigned int ml_monitor(unsigned int owner)
{
	switch (owner) {
	case ML_STAT: return ML_BINDER;
	case ML_HS: return ML_SIG;
	case ML_SIG: case ML_BINDER: case ML_PKG: return owner;
	default: return 0;
	}
}

static inline int ml_valid(const struct ml_request *r, unsigned int size,
			   unsigned int uid)
{
	if (size != sizeof(*r) || (uid && uid != 1000) ||
	    r->src != ML_USER || r->dst != ML_KERNEL || !ml_monitor(r->owner))
		return 0;
	if (r->type == ML_LOOP)
		return !uid && ml_monitor(r->owner) == r->owner;
	if (r->type != ML_DOWN)
		return 0;
	if (r->owner == ML_PKG)
		return r->arg == ML_CLEAR ||
		       ((r->arg == ML_ADD || r->arg == ML_DEL) && r->uid >= 10000 &&
			r->uid <= 0x7fffffff);
	return r->owner == ML_HS || (r->owner == ML_STAT && r->arg <= 0x7fffffff);
}

/* Single-use watches. Caller owns the lock and bounds the UID range. */
struct ml_watches { __u32 slots[ML_SLOTS], count; };
static inline int ml_watch(struct ml_watches *w, unsigned int cmd, __u32 uid)
{
	int i, empty = -1;

	if (cmd == ML_CLEAR) {
		*w = (struct ml_watches){};
		return 1;
	}
	if (!uid || (cmd != ML_ADD && cmd != ML_DEL))
		return 0;
	for (i = 0; i < ML_SLOTS; ++i) {
		if (w->slots[i] == uid) {
			if (cmd == ML_DEL) {
				w->slots[i] = 0;
				w->count--;
			}
			return 1;
		}
		if (!w->slots[i])
			empty = i;
	}
	if (cmd != ML_ADD || empty < 0)
		return 0;
	w->slots[empty] = uid;
	w->count++;
	return 1;
}
#endif
