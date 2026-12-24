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
    # Runtime wake and QMI must not inherit a system-sleep recovery policy.
    base = git("show", before + root + "platform/cnss2/pci.c")
    for signature in ("int cnss_pci_resume_bus(", "int cnss_auto_resume(",
                      "static int cnss_pci_runtime_resume(", "int cnss_pci_qmi_send_get(",
                      "int cnss_pci_suspend_bus("):
        assert body(pci, signature) == body(base, signature), signature
    assert pci.count("cnss_pci_link_down(") == base.count("cnss_pci_link_down(")
    assert "cnss_pci_link_down(" not in resume and "module_param_cb(pci_reset" not in main
    assert resume.count("cnss_self_recovery(") == 1
    assert (resume.index("ret = cnss_pci_resume_bus(") < resume.index("if (ret &&")
            < resume.index("failed_resume = true") < resume.index("mutex_unlock")
            < resume.index("clear_bit(CNSS_IN_SUSPEND_RESUME") < resume.index("if (failed_resume")
            < resume.index("cnss_self_recovery("))
    for guard in ("CNSS_IN_SUSPEND_RESUME", "PCI_LINK_UP", "CNSS_MHI_SUSPEND",
                  "pci_is_enabled", "CNSS_DEV_ERR_NOTIFY", "recovery_enabled",
                  "CNSS_DRIVER_PROBED", "CNSS_FW_READY", "SKIP_RECOVERY"):
        assert guard in resume, guard
    cold = body(main, "static int cnss_recovery_powerup(")
    assert cold.count("cnss_bus_dev_powerup(") == 2 and "cnss_bus_dev_shutdown(" not in cold
    assert "clear_bit(CNSS_FW_BOOT_RECOVERY" in cold and "clear_bit(CNSS_DRIVER_RECOVERY" in cold
    assert main.count("cnss_recovery_powerup(plat_priv)") == 3
    event = main.split("case CNSS_DRIVER_EVENT_RETRY_POWERUP:")[-1].split("case CNSS_DRIVER_EVENT_RECOVERY:")[0]
    assert event.index("cnss_can_retry_powerup") < event.index("test_and_set_bit") < event.index("cnss_recovery_powerup")
    write = body(hdd, "static ssize_t wlan_hdd_state_ctrl_param_write(")
    assert write.index("wait_for_completion_timeout") < write.index("turning_on && cds_is_driver_recovering()") < write.index("pld_device_self_recovery")
    assert "hdd_start_complete(" not in write and "cds_set_recovery_in_progress(" not in write
    extras = ["drivers/marble-wlan-rx-flush.patch", "drivers/marble-wlan-qmi-vote.patch",
              "drivers/marble-wlan-tx-ac-threshold.patch",
              "drivers/marble-wlan-on-retry.patch"]
    stack = []
    for extra in extras:
        positions.append(script.index('git -C modules apply "$repo/patches/' + extra + '"'))
        assert positions[-1] > positions[-2]
        snapshot = git("write-tree")
        stack.append((extra, snapshot))
        git("apply", "--cached", "--whitespace=error-all", str(repo / "patches" / extra))
        git("diff", "--cached", "--check", snapshot)
    rx = git("show", root + "qcacld-3.0/core/dp/txrx3.0/dp_rx_thread.c")
    assert "nbuf_queued += qdf_nbuf_get_gso_segs(head_ptr);" in rx
    assert "num_list_elements += qdf_nbuf_get_gso_segs(nbuf_list);" in rx
    flush = body(rx, "QDF_STATUS dp_rx_thread_flush_by_vdev_id(")
    assert (flush.index("QDF_NBUF_CB_RX_NUM_ELEMENTS_IN_LIST(")
            < flush.index("num_list_elements += qdf_nbuf_get_gso_segs(nbuf_list_head);")
            < flush.index("rx_flushed += num_list_elements;") < flush.index("qdf_nbuf_list_free("))
    updated = git("show", root + "platform/cnss2/pci.c")
    sig = "int cnss_pci_qmi_send_get("
    get = body(updated, sig)
    assert updated.replace(get, body(pci, sig)) == pci
    assert (get.index("mutex_lock(") < get.index("cnss_pci_resume_bus(")
            < get.index("if (ret)") < get.index("goto out;")
            < get.index("qmi_send_usage_count++") < get.index("out:")
            < get.index("mutex_unlock(") < get.index("return ret;"))
    tx = git("show", root + "qca-wifi-host-cmn/dp/wifi3.0/dp_tx_desc.h")
    alloc = tx.split("if (qdf_unlikely(is_pause))", 1)[1].split("soc->pause_cb", 1)[0]
    for prev, ac, queue in (("BE_BK", "VI", "VI"), ("VI", "VO", "VO"), ("VO", "HI", "PRIORITY")):
        case = alloc.split(f"case FLOW_POOL_{prev}_PAUSED:", 1)[1].split("case ", 1)[0]
        assert (case.index(f"if (pool->avail_desc > pool->stop_th[DP_TH_{ac}])")
                < case.index("break;") < case.index(f"act = WLAN_NETIF_{queue}_QUEUE_OFF;"))
    final = git("show", root + "platform/cnss2/main.c")
    request = body(final, "static int cnss_request_recovery(")
    assert (request.index("READ_ONCE(plat_priv->retry_powerup)")
            < request.index("return cnss_driver_event_post(")
            < request.index("if (retry_only)") < request.index("return -EAGAIN;")
            < request.index("cnss_schedule_recovery("))
    assert "cnss_request_recovery(dev, CNSS_REASON_DEFAULT, true)" in body(final, "int cnss_retry_powerup(")
    assert "cnss_request_recovery(dev, reason, false)" in body(final, "int cnss_self_recovery(")
    assert "EXPORT_SYMBOL(cnss_retry_powerup);" in final
    assert "extern int cnss_retry_powerup(struct device *dev);" in git("show", root + "platform/inc/cnss2.h")
    pld = git("show", root + "qcacld-3.0/core/pld/src/pld_pcie.c")
    route = body(pld, "void pld_pcie_device_self_recovery(")
    assert (route.index("case PLD_REASON_RETRY_POWERUP:") < route.index("cnss_retry_powerup(dev);")
            < route.index("return;") < route.index("cnss_self_recovery("))
    final_hdd = git("show", root + "qcacld-3.0/core/hdd/src/wlan_hdd_main.c")
    assert final_hdd != hdd and final_hdd.replace("PLD_REASON_RETRY_POWERUP", "PLD_REASON_DEFAULT") == hdd
    for extra, snapshot in reversed(stack):
        git("apply", "--cached", "--reverse", str(repo / "patches" / extra))
        assert git("write-tree") == snapshot
    git("apply", "--cached", "--reverse", str(repo / "patches" / patches[-1]))
    assert git("write-tree") == before
    print(pin, "patch sequence, source guards, reverse tree OK")
