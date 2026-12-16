// SPDX-License-Identifier: GPL-2.0-only
/*
 * Marble side fingerprint HAL event interface.
 * Based on MiCode/Xiaomi_Kernel_OpenSource marble-s-oss, 48952ed36228,
 * drivers/input/fingerprint/xiaomi_fp/xiaomi_fingerprint.c (Wuzhen).
 * The sensor and authentication remain owned by their existing drivers/HAL.
 */
#include <linux/device.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/slab.h>
#include <linux/sysfs.h>

struct xiaomi_fp_data {
	int fingerdown;
};

static ssize_t fingerdown_show(struct device *dev,
			       struct device_attribute *attr, char *buf)
{
	struct xiaomi_fp_data *fp = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%d\n", READ_ONCE(fp->fingerdown));
}

static ssize_t fingerdown_store(struct device *dev,
				struct device_attribute *attr,
				const char *buf, size_t count)
{
	struct xiaomi_fp_data *fp = dev_get_drvdata(dev);

	/* Stock HAL uses the leading ASCII byte, sometimes with padding. */
	if (!count || (buf[0] != '0' && buf[0] != '1'))
		return -EINVAL;

	WRITE_ONCE(fp->fingerdown, buf[0] - '0');
	/* Stock userspace polls for each down event, including repeated ones. */
	if (buf[0] == '1')
		sysfs_notify(&dev->kobj, NULL, "fingerdown");

	return count;
}

/* Stock init.mfp-daemon.rc sets system:graphics 0664 at early-boot. */
static DEVICE_ATTR(fingerdown, 0600, fingerdown_show, fingerdown_store);

static struct attribute *xiaomi_fp_attrs[] = {
	&dev_attr_fingerdown.attr,
	NULL,
};

static const struct attribute_group xiaomi_fp_group = {
	.attrs = xiaomi_fp_attrs,
};

static int xiaomi_fp_probe(struct platform_device *pdev)
{
	struct xiaomi_fp_data *fp;

	if (!pdev->dev.of_node)
		return -ENODEV;

	fp = devm_kzalloc(&pdev->dev, sizeof(*fp), GFP_KERNEL);
	if (!fp)
		return -ENOMEM;

	platform_set_drvdata(pdev, fp);
	return devm_device_add_group(&pdev->dev, &xiaomi_fp_group);
}

static const struct of_device_id xiaomi_fp_of_match[] = {
	{ .compatible = "xiaomi-fingerprint" },
	{ }
};
MODULE_DEVICE_TABLE(of, xiaomi_fp_of_match);

static struct platform_driver xiaomi_fp_driver = {
	.probe = xiaomi_fp_probe,
	.driver = {
		.name = "xiaomi-fp",
		.of_match_table = xiaomi_fp_of_match,
	},
};
builtin_platform_driver(xiaomi_fp_driver);

MODULE_DESCRIPTION("Marble Xiaomi fingerprint HAL event interface");
MODULE_LICENSE("GPL");
