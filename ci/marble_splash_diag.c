// SPDX-License-Identifier: GPL-2.0-only
/* Diagnostic build only. Based on the marble 6.18 splash console geometry.
 * No new mappings of ordinary DRAM. Never write after DRM starts probing.
 */
#include <linux/init.h>
#include <linux/font.h>
#include <linux/mm.h>
#include <linux/io.h>
#include <linux/memblock.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/spinlock.h>
#include <linux/notifier.h>
#include <linux/panic_notifier.h>
#include <asm/cacheflush.h>
#include <trace/events/printk.h>

#define DIAG_BASE 0xb8000000ULL
#define DIAG_SIZE 0x02b00000U
#define PITCH 4320U
#define FIRST_ROW 576U
#define NROWS 42U
#define COLS 62U
#define OFFSET (PITCH * FIRST_ROW)
#define LENGTH (PITCH * NROWS * 32U)

static DEFINE_RAW_SPINLOCK(diag_lock);
static u8 *canvas;
static bool wc;
static unsigned int line_no;

static void draw_line(const char *msg, size_t n, bool stop)
{
	unsigned long flags;
	unsigned int x, y, i, row;
	const u8 *font = font_vga_8x16.data;
	u8 *start;

	if (!READ_ONCE(canvas))
		return;
	if (!stop) {
		if (!raw_spin_trylock_irqsave(&diag_lock, flags))
			return;
	} else {
		raw_spin_lock_irqsave(&diag_lock, flags);
	}
	if (!canvas)
		goto out;
	row = line_no ? 1 + (line_no - 1) % (NROWS - 1) : 0;
	start = canvas + row * PITCH * 32U;
	for (y = 0; y < 16; y++) {
		u32 *p = (u32 *)(start + y * 2 * PITCH) + 32;
		for (i = 0; i < COLS; i++) {
			u8 ch = i < n ? msg[i] : ' ';
			u8 bits = font[(ch >= 32 && ch <= 126 ? ch : ' ') * 16 + y];
			for (x = 0; x < 8; x++) {
				u32 color = bits & (0x80 >> x) ? 0xffffffffU :
					(stop ? 0xff800000U : row ? 0xff000000U : 0xff003377U);
				WRITE_ONCE(p[0], color);
				WRITE_ONCE(p[1], color);
				WRITE_ONCE(p[PITCH/4], color);
				WRITE_ONCE(p[PITCH/4+1], color);
				p += 2;
			}
		}
	}
	if (!wc)
		dcache_clean_poc((unsigned long)start, (unsigned long)start + PITCH * 32U);
	wmb();
	line_no++;
	if (stop)
		WRITE_ONCE(canvas, NULL);
out:
	raw_spin_unlock_irqrestore(&diag_lock, flags);
}

static void diag_line(const char *msg)
{
	draw_line(msg, strlen(msg), false);
}

static void diag_trace(void *unused, const char *s, size_t n)
{
	const char *prefix = "marble-recovery: ";
	const char *p;

	if (!READ_ONCE(canvas))
		return;
	p = strnstr(s, prefix, n);
	if (p) {
		p += strlen(prefix);
		draw_line(p, n - (p - s), false);
	}
}

static int diag_module(struct notifier_block *nb, unsigned long event, void *ptr)
{
	struct module *mod = ptr;
	char buf[COLS+1];
	bool stop;
	int n;

	if (!READ_ONCE(canvas) || event != MODULE_STATE_COMING)
		return NOTIFY_DONE;
	stop = !strcmp(mod->name, "msm_drm") || !strcmp(mod->name, "msm");
	n = scnprintf(buf, sizeof(buf), "%03u %s %s", READ_ONCE(line_no),
		      stop ? "HANDOFF" : "module", mod->name);
	draw_line(buf, n, stop);
	return NOTIFY_DONE;
}

static int diag_panic(struct notifier_block *nb, unsigned long event, void *ptr)
{
	if (READ_ONCE(canvas) && !raw_spin_is_locked(&diag_lock))
		diag_line("KERNEL PANIC BEFORE DRM - check ramoops");
	return NOTIFY_DONE;
}

static struct notifier_block before_probe = { .notifier_call = diag_module, .priority = INT_MAX };
static struct notifier_block panic_nb = { .notifier_call = diag_panic };

static int __init marble_diag_begin(void)
{
	struct device_node *np;
	const char *label;
	phys_addr_t pa;
	u32 reg[4];
	bool ok;

	BUILD_BUG_ON(OFFSET + LENGTH > DIAG_SIZE);
	if (PAGE_SIZE != 4096)
		return 0;
	if (!of_machine_is_compatible("qcom,ukee"))
		return 0;
	np = of_find_node_by_path("/reserved-memory/splash_region");
	if (!np)
		return 0;
	ok = of_device_is_available(np) && !of_property_read_bool(np, "reusable") &&
	     !of_property_read_string(np, "label", &label) &&
	     !strcmp(label, "cont_splash_region") &&
	     of_property_count_u32_elems(np, "reg") == 4 &&
	     !of_property_read_u32_array(np, "reg", reg, 4) &&
	     !reg[0] && reg[1] == DIAG_BASE && !reg[2] && reg[3] == DIAG_SIZE;
	wc = of_property_read_bool(np, "no-map");
	of_node_put(np);
	if (!ok || !memblock_is_region_memory(DIAG_BASE, DIAG_SIZE))
		return 0;
	for (pa = DIAG_BASE + OFFSET; pa < DIAG_BASE + OFFSET + LENGTH; pa += PAGE_SIZE) {
		if (wc ? memblock_is_map_memory(pa) :
		    (!memblock_is_map_memory(pa) || !memblock_is_reserved(pa) ||
		     !pfn_valid(PHYS_PFN(pa)) || !PageReserved(pfn_to_page(PHYS_PFN(pa)))))
			return 0;
	}
	if (register_module_notifier(&before_probe))
		return 0;
	canvas = wc ? (u8 __force *)ioremap_wc(DIAG_BASE + OFFSET, LENGTH) :
		      (u8 *)phys_to_virt(DIAG_BASE + OFFSET);
	if (!canvas)
		return 0;
	diag_line("MARBLE 6.6 / YARP DIAG 01   STOP AT DRM HANDOFF");
	diag_line("K01 early initcalls - splash reservation checked");
	if (register_trace_console(diag_trace, NULL))
		diag_line("K02 printk trace unavailable");
	atomic_notifier_chain_register(&panic_notifier_list, &panic_nb);
	return 0;
}
early_initcall(marble_diag_begin);

static int __init marble_diag_late(void)
{
	diag_line("K03 late initcalls - next: Android init");
	return 0;
}
late_initcall_sync(marble_diag_late);
