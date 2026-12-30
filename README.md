# Marble 6.6 for AOSP

## Supported device

Xiaomi marble (Redmi Note 12 Turbo / POCO F5, SM7475). This branch builds a
Rootless kernel kit for LineageOS and other AOSP-based ROMs targeting stock
vendor. Device-specific ROM integration is required. LineageOS runtime
compatibility has not been verified.

## Kernel baseline

Linux 6.6.165, android15-6.6, KMI generation 8, 4 KiB pages. The release
uses the assembled kernel Git ID. The kit retains ThinLTO, CFI, BTF, module
signatures, symbol versioning, SELinux support and the common stability fixes.

| Area | aosp | main |
| --- | --- | --- |
| Build | Rootless only, local Linux | HyperOS / HyperT |
| Memory votes | Qualcomm memlat and DCVS | Includes MI_DCVS_ARBI |
| Hardware | WALT, KGSL, CNSS, display, touch and fingerprint | Shared device interfaces |
| Output | Image and matching modules | HyperOS integration workflow |

The AOSP kernel drops mi_dcvs_arbi_step and memlat_get_mi_cpu_stats.
Never mix Image and modules from different builds, even with identical
uname output. Compare BUILD.json and SHA256SUMS. Each clean build generates
its own signing key. Keep private build files local.

## Build requirements

Use x86-64 Linux or WSL2 on a case-sensitive Linux filesystem. Use a path
without spaces. Allow about 25 GiB free space and 16 GiB RAM. Use Python
3.11 or newer. On Ubuntu 24.04 install the host tools with

```sh
sudo apt-get update
sudo apt-get install -y git ca-certificates curl build-essential bc bison flex gcc-aarch64-linux-gnu libelf-dev libssl-dev libdw-dev liblz4-tool libzstd-dev zstd kmod openssl pahole device-tree-compiler python3 python3-cryptography rsync cpio unzip xz-utils
```

## Build instructions

```sh
git clone -b aosp https://github.com/AMD178B/Marble-6.6-Porting.git
cd Marble-6.6-Porting
bash make.sh
```

Use a clean checkout and an unused out directory. Save an earlier out
directory elsewhere before rebuilding. Public Git repositories and Android
Clang r510928 are pinned in [the lock file](config/upstream-lock.json).
[Input checks](ci/inputs.py) pin the toolchain archive, module lists and
device images. No other checkout or signing key is required. Optional
MARBLE_INPUTS selects a directory for downloaded inputs only.

## Build outputs

Find the ZIP and its SHA-256 in out/dist. Extract it and run
`sha256sum -c SHA256SUMS`. The kit includes Image, Image.gz, config,
Module.symvers, System.map, a public certificate, BUILD.json and these paths.

- vendor_boot/lib/modules contains the early ramdisk modules and indexes.
- vendor_dlkm/lib/modules contains the complete set, including copies of
  the early modules. Preload modules.load.gki before modules.load and
  signal readiness only after successful loading. Preserve the blocklist.
- dtb/dtb is extracted from the pinned public vendor boot image. The
  original signed dtbo/dtbo.img is verified and its overlays round-tripped
  with dtc. Neither is compiled from board sources by this build.

## Vendor requirements

The reference vendor is marble OS3.0.5.0.VMRCNXM. Other revisions need
independent checks. Match the panel, board ID, firmware, boot header,
ramdisk layout and AVB chain. Adapt init, fstab, ueventd and SELinux labels
for the target ROM. Check Power and Thermal HAL nodes, graphics libraries,
TouchFeature, Goodix, camera and FastRPC. Do not reuse a 5.10 module list.
A separate system_dlkm layout requires new indexes and dependency checks.

Millet, Minet and MiWiLL interfaces remain available for vendor clients.
The build does not install or require PowerKeeper or Greeze. Check for
ROM-specific writes to removed DDR policy nodes.

## Known limitations

This is a developer kit. It cannot be flashed as a ROM. Boot, suspend,
radio, charging and multimedia need device testing. There is no guarantee
of compatibility with third-party root implementations. ROM maintainers
own integration and regression testing. Historical notes describe older
targets. Use this README for the aosp branch.

## Credits

ZeroArch, Linux contributors, AOSP, Qualcomm Innovation Center, The Linux
Foundation, tgiraud2007, the SM8450 community, LineageOS contributors and
BaSO4X for the [public board inputs](https://github.com/BaSO4X/marble_rom_build).
See [NOTICE](NOTICE.md) and the individual patches for attribution.

## License

Linux kernel changes follow GPL-2.0 and applicable file notices. Original
documentation is CC BY 4.0. The separate userspace compatibility sources
are MIT licensed. See [LICENSES](LICENSES/). Check distribution rights for
device inputs and provide corresponding source when distributing builds.
