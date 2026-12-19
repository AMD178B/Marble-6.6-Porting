// SPDX-License-Identifier: GPL-2.0-only
/* Standalone marble 5.10 v1 ABI on Linux 6.6. */
#define MF_MIWILL 0
#define MF_PERIOD (5 * HZ)
#define MF_EVENT 2
#define MF_ATTR 1
#include "marble_flow.h"

static const struct nla_policy minet_policy[2] = {
	[1] = { .type = NLA_BINARY, .len = 8 + 4 * MF_APPS },
};

static const struct genl_ops minet_ops[] = {
	{ .cmd = 1, .flags = GENL_ADMIN_PERM, .doit = mf_command },
};

static const struct genl_multicast_group minet_groups[] = {
	{ .name = "minet_event", .flags = GENL_UNS_ADMIN_PERM },
};

static struct genl_family mf_family = {
	.name = "minet_genl",
	.version = 1,
	.maxattr = 1,
	.policy = minet_policy,
	.module = THIS_MODULE,
	.ops = minet_ops,
	.n_ops = ARRAY_SIZE(minet_ops),
	.mcgrps = minet_groups,
	.n_mcgrps = ARRAY_SIZE(minet_groups),
};

module_init(mf_init);
module_exit(mf_exit);
MODULE_LICENSE("GPL v2");
MODULE_DESCRIPTION("Marble Minet UID flow reporting");
