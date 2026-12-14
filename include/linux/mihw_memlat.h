/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_MIHW_MEMLAT_H
#define _LINUX_MIHW_MEMLAT_H

#include <linux/kconfig.h>
#include <linux/types.h>

/* Two completed PMU intervals on ONE CPU. All counts are deltas. */
struct mi_memlat_delta {
	u64 instructions;
	u64 ddr_misses;
	u64 backend_stalls;
	u64 ddr_writebacks;
};

struct mi_memlat_cpu_stats {
	struct mi_memlat_delta previous;
	struct mi_memlat_delta latest;
	u32 active_mhz;
	bool has_stalls;
	bool has_writebacks;
};

#ifdef CONFIG_MI_DCVS_ARBI
#if IS_REACHABLE(CONFIG_QCOM_MEMLAT)
/* Caller owns the copy. On error out is unchanged. Never call under ctrs_lock. */
int memlat_get_mi_cpu_stats(unsigned int cpu, struct mi_memlat_cpu_stats *out);
#endif

/* Only the modular sampler calls into the built-in policy, never the reverse. */
int mi_dcvs_arbi_step(const struct mi_memlat_cpu_stats *stats, u32 *cpu_mhz);
#endif

#endif
