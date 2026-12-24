#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline patch replay against an existing vendor checkout, no build or device."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[1]
modules = Path(sys.argv[1]).resolve()
pin = json.loads((repo / "config/upstream-lock.json").read_text())["sources"]["vendor_modules"]["revision"]
patches = ["drivers/0001-0002-group-e.mbox", "thinlto/drivers.patch",
           "drivers/marble-wlan-recovery.patch"]
env = os.environ.copy()
env["GIT_NO_LAZY_FETCH"] = "1"


def git(*args):
    return subprocess.check_output(["git", "-C", modules, *args], env=env).decode().strip()


def body(src, start):
    return src.split(start, 1)[1].split("\n}", 1)[0]


if not __debug__:
    raise RuntimeError("assertions required")
script = (repo / "ci/marble-sources.sh").read_text()
positions = [script.index('git -C modules apply "$repo/patches/' + p + '"') for p in patches]
assert positions == sorted(positions)
assert git("rev-parse", "HEAD") == pin
objects = git("rev-parse", "--path-format=absolute", "--git-path", "objects")
with tempfile.TemporaryDirectory() as tmp:
    env.update(GIT_INDEX_FILE=tmp + "/index", GIT_OBJECT_DIRECTORY=tmp + "/objects",
               GIT_ALTERNATE_OBJECT_DIRECTORIES=objects)
    Path(env["GIT_OBJECT_DIRECTORY"]).mkdir()
    git("read-tree", pin)
    for patch in patches:
        if patch == patches[-1]:
            before = git("write-tree")
        git("apply", "--cached", "--whitespace=error-all" if patch == patches[-1] else "--whitespace=warn", str(repo / "patches" / patch))
    git("diff", "--cached", "--check", before)
    root = ":qcom/opensource/wlan/"
    pci = git("show", root + "platform/cnss2/pci.c")
    main = git("show", root + "platform/cnss2/main.c")
    hdd = git("show", root + "qcacld-3.0/core/hdd/src/wlan_hdd_main.c")
    resume = body(pci, "static int cnss_pci_resume(struct device *dev)")
    tail = resume.split("if (pci_priv->pci_link_down_ind)", 1)[1]
    assert tail.count("return ") == 1 and "goto out;" not in tail
    assert tail.index("mutex_unlock") < tail.index("cnss_pci_resume_driver") < tail.index("finish:")
    assert tail.index("finish:") < tail.index("drv_connected_last = 0") < tail.index("clear_bit(CNSS_IN_SUSPEND_RESUME")
    bus = body(pci, "int cnss_pci_resume_bus(")
    assert bus.count("goto recover;") == 2 and "cnss_pci_link_down(" in bus.split("recover:")[1]
    cold = body(main, "static int cnss_recovery_powerup(")
    assert cold.count("cnss_bus_dev_powerup(") == 2 and "cnss_bus_dev_shutdown(" not in cold
    assert "clear_bit(CNSS_FW_BOOT_RECOVERY" in cold and "clear_bit(CNSS_DRIVER_RECOVERY" in cold
    assert main.count("cnss_recovery_powerup(plat_priv)") == 3
    event = main.split("case CNSS_DRIVER_EVENT_RETRY_POWERUP:")[-1].split("case CNSS_DRIVER_EVENT_RECOVERY:")[0]
    assert event.index("cnss_can_retry_powerup") < event.index("test_and_set_bit") < event.index("cnss_recovery_powerup")
    write = body(hdd, "static ssize_t wlan_hdd_state_ctrl_param_write(")
    assert write.index("wait_for_completion_timeout") < write.index("turning_on && cds_is_driver_recovering()") < write.index("pld_device_self_recovery")
    assert "hdd_start_complete(" not in write and "cds_set_recovery_in_progress(" not in write
    git("apply", "--cached", "--reverse", str(repo / "patches" / patches[-1]))
    assert git("write-tree") == before
    print(pin, "patch sequence, source guards, reverse tree OK")
