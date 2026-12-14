// SPDX-License-Identifier: GPL-2.0-only
/*
 * DDR sampling policy adapted from MiCode/Xiaomi_Kernel_OpenSource,
 * darwin-w-oss 7889d0dc090b, MI_DCVS_ARBI.
 * The monitor owns its frequency table. Never cache a PMU or table pointer.
 */
#include <asm/barrier.h>
#include <linux/compiler.h>
#include <linux/cpu.h>
#include <linux/device.h>
#include <linux/device/bus.h>
#include <linux/errno.h>
#include <linux/export.h>
#include <linux/init.h>
#include <linux/kobject.h>
#include <linux/kstrtox.h>
#include <linux/mihw_memlat.h>
#include <linux/minmax.h>
#include <linux/sysfs.h>

static bool enabled;
static bool partial;
static bool ready;

static ssize_t dcvs_arbi_enable_show(struct kobject *kobj,
				     struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", (unsigned int)READ_ONCE(enabled));
}

static ssize_t dcvs_arbi_enable_store(struct kobject *kobj,
				      struct kobj_attribute *attr,
				      const char *buf, size_t count)
{
	bool value;
	int ret = kstrtobool(buf, &value);

	if (ret)
		return ret;
	WRITE_ONCE(enabled, value);
	return count;
}

static ssize_t dcvs_arbi_partial_on_show(struct kobject *kobj,
					 struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", (unsigned int)READ_ONCE(partial));
}

static ssize_t dcvs_arbi_partial_on_store(struct kobject *kobj,
					  struct kobj_attribute *attr,
					  const char *buf, size_t count)
{
	bool value;
	int ret = kstrtobool(buf, &value);

	if (ret)
		return ret;
	WRITE_ONCE(partial, value);
	return count;
}

static struct kobj_attribute enable_attr = __ATTR_RW(dcvs_arbi_enable);
static struct kobj_attribute partial_attr = __ATTR_RW(dcvs_arbi_partial_on);

static struct attribute *arbi_attrs[] = {
	&enable_attr.attr,
	&partial_attr.attr,
	NULL,
};

static const struct attribute_group arbi_group = {
	.name = "ddr",
	.attrs = arbi_attrs,
};

/* Equivalent to x > factor * y, including near U64_MAX. */
static bool exceeds(u64 x, u64 y, u32 factor)
{
	return x && (x - 1) / factor >= y;
}

/* Return a signed row offset. No I/O, new voter, or cross-CPU history. */
int mi_dcvs_arbi_step(const struct mi_memlat_cpu_stats *stats, u32 *cpu_mhz)
{
	const struct mi_memlat_delta *a, *b;
	bool up, down;

	/* Pair with init's release only after both controls are installed. */
	if (!stats || !cpu_mhz || !*cpu_mhz || !smp_load_acquire(&ready) ||
	    !READ_ONCE(enabled))
		return 0;

	a = &stats->previous;
	b = &stats->latest;
	if (stats->has_stalls)
		*cpu_mhz = min(*cpu_mhz, stats->active_mhz);
	if (READ_ONCE(partial))
		return 0;

	down = exceeds(b->instructions, a->instructions, 2) &&
	       exceeds(a->ddr_misses, b->ddr_misses, 2);
	up = exceeds(b->ddr_misses, a->ddr_misses, 2);
	if (stats->has_stalls) {
		down |= exceeds(a->backend_stalls, b->backend_stalls, 2);
		up |= exceeds(b->backend_stalls, a->backend_stalls, 2);
	}
	if (stats->has_writebacks)
		down |= exceeds(b->ddr_writebacks, a->ddr_writebacks, 10);

	return (int)up - (int)down;
}
EXPORT_SYMBOL_GPL(mi_dcvs_arbi_step);

static int __init dcvs_arbi_init(void)
{
	struct device *root;
	struct kobject *dir;
	int ret;

	root = bus_get_dev_root(&cpu_subsys);
	if (!root)
		return -ENODEV;
	dir = kobject_create_and_add("dcvs_arbi", &root->kobj);
	put_device(root);
	if (!dir)
		return -ENOMEM;

	/* Built-in and permanent. Publish the policy only with a working switch. */
	WRITE_ONCE(enabled, true);
	ret = sysfs_create_group(dir, &arbi_group);
	if (ret) {
		kobject_put(dir);
		return ret;
	}
	/* Publish the initialized switches to sampling workers. */
	smp_store_release(&ready, true);
	return 0;
}
late_initcall(dcvs_arbi_init);
