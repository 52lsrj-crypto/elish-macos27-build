# 小米平板 5 Pro Wi-Fi (`elish`) 原生 macOS 27.3 移植工作区

本目录接手自 ChatGPT 分享会话《小米平板刷mac系统》（止于 `v0.8`），并改建在**真实最新开源上游**之上：

- [`elish-XNU/UniXNU-elish`](https://github.com/elish-XNU/UniXNU-elish)（2026-12-19 更新）：已在真机 `elish` 上跑通 iPadOS 17.7.11 主屏幕（`fastboot boot`、UFS/APFS、RAM Data、NT36523 触摸、PM8150 按键、KTZ8866 背光、QCA6390 Wi-Fi/BT 内核栈）
- [`elish-XNU/elish-uefi`](https://github.com/elish-XNU/elish-uefi)：`elish` 的 Mu-Silicium UEFI 覆盖层（基底为 `xVanTuring/uefi-pipa` @ `1f6a1520f84c699a6f748e7b0b0ee72b79c7997b`）
- [`DevEslam1/UniXNU-pipa-macos27`](https://github.com/DevEslam1/UniXNU-pipa-macos27)：同款骁龙 870（SM8250-AC）的 macOS 27.3 (`26C5035r`) 格式 2 工程，包含三层软件 PAC（`HAS_SW_PAC`）和 11 个 `xnu-12377` 补丁
- [`UniXNU/UniXNU`](https://github.com/UniXNU/UniXNU)：主构建框架及 `macos-27.3-26C5035r` OS profile

## 目标设备参数（已与 `UniXNU-elish` 核实）

- 机型：小米平板 5 Pro Wi-Fi（`elish`，8GB + 256GB，BL 已解锁）
- SoC：Qualcomm Snapdragon 870（SM8250-AC / Kryo 585，ARMv8.2-A，无硬件 PAC）
- DRAM：`base = 0x80000000`，8 GiB `dram_size = 0x200000000`（建议首次上机前用 `/proc/iomem` 复核）
- `userdata`（LUN 0）：`first_lba = 0x290000`，`last_lba = 0x3b036ff`，`lba_bytes = 4096`
- 时钟：硬件 `CNTFRQ_EL0 = 19200000 Hz`；macOS 27 通过 `timebase-hz=24000000 timebase-user=1` 按 `5/4` 缩放
- 启动策略：优先 `fastboot boot` 临时启动 + GOP 软件渲染，不改写安卓分区

## 与 `pipa`（小米平板 6）的关键硬件差异（不可直接照抄）

| 子系统 | `pipa`（小米平板 6） | `elish`（小米平板 5 Pro Wi-Fi） |
| --- | --- | --- |
| 内存 | 16 GiB 升级机（`0x980000000`） | 8 GiB（`0x200000000`），`owned_memory_size` 设为 4 GiB |
| 分区 LBA | `0x293000..0x1d387fa` | `0x290000..0x3b036ff` |
| 屏幕 | 1800×2880 双 DSI（144Hz） | 1600×2560 k81 双 CPhY（120Hz） |
| 触摸 | Novatek NT36532 | Novatek NT36523（SPI QUPv3 SE4, IRQ TLMM 39, 无 reset GPIO） |
| UEFI | `uefi-pipa` | `uefi-pipa @ 1f6a1520` + `elish-XNU/elish-uefi` 覆盖层 |

## 已在本机通过的验证

运行 `python3 scripts/check-elish-macos27.py` 可复现全部离线测试：

- `make-elish-macos-adt.py --macos-identity --verify` 生成并校验 `Mac17,11` / `xiaomi,elish` 设备树（`17,988` 字节）
- `make-elish-macos-adt.py --ipad-identity --verify` 生成并校验 `iPad7,1` / `xiaomi,elish` 设备树（`13,452` 字节）
- Tier 1 静态 ARM64e PAC/LRCPC/PSTATE 重写器与 rootfs 管线（15 + 3 项测试）
- Tier 2/Tier 3 软件 PAC C11 宿主机测试（使用本机 Apple Clang 21 `-std=c11 -O2 -Wall -Wextra -Werror` 编译并运行通过）
- **完整 181 个 `xnu-12377.121.6` 补丁实测应用：181 / 181 通过，0 失败**（基于固定提交 `ac9718fb1af618d5ce8678d0dc6e8a58f252216f`；已修复 `patches/xnu-12377/07-trace-gpubundles-open-cs.patch` 在 `IOUserClient.cpp:6695` 与 `unixnu_note_uc_call` 的 1 处上下文冲突）
- `elish` 硬件驱动已归档到 `drivers/ShengUfs/` 与 `package/elish-hw/`（NT36523 触摸、PM8150 按键、KTZ8866 背光、QCA6390 射频、Adreno 650 GMU）
- 已提供 GitHub Actions `macos-26` Apple Silicon 云端构建工作流 `.github/workflows/macos-build.yml`（可替代本机安装完整 Xcode）

## 静态审计发现的上游 `elish-uefi` 注意事项

- `elish-uefi/Platforms/Xiaomi/elishPkg/elish.fdf` 第 100 行仍引用 `pipa/AcpiTables.inf`（上游 WIP）
- `elish-uefi/Resources/Configs/elish.toml` 写的是 `pagesize=2048 / base=0x10000000 / tags_offset=0x100`，而真机跑通的 `UniXNU-elish/board.toml` 用的是 `pagesize=4096 / base=0 / tags_offset=0x1e00000`；打包 `boot.img` 时以真机参数为准并核对 ABL 返回结果

## 距离真正编译出可上机 `boot.img` 的剩余阻塞项

1. **宿主工具链缺口**（当前本机：macOS 26.7.4 `x86_64`，仅装了 CommandLineTools）：
   - 缺少完整 `/Applications/Xcode.app`（`iig`、`iphoneos` SDK、`ld-classic`）——或者使用已备好的 `.github/workflows/macos-build.yml` 在 GitHub `macos-26` runner 上构建
   - 缺少 Python 3.11+（`UniXNU` 构建驱动依赖标准库 `tomllib`）
   - 缺少 Homebrew 工具：`llvm`（`ld64.lld`/`lld-link`）、`dtc`、`mtools`、`cmake`、`ninja`、`adb`/`fastboot`
2. **外部输入文件**：
   - `UniversalMac_27.3_26C5035r_Restore.ipsw`（用于提取 kernelcache、trustcache、SystemOS/OS 镜像）
   - `elish` 原厂固件提取的 `Binaries/elish/` 厂商 DXE 驱动及 `elish.dtb`（不随 Git 仓库分发）
3. **代码适配待补齐**（继承自 `UniXNU-pipa-macos27` 已知待办）：
   - `build-gop-legacy-display.py` 目前仍是 iPadOS 17.7.11 绑定，需要从 `26C5035r` kernelcache 生成 macOS 27 类绑定
   - 真机上尚未验证 ARMv8.2-A + 软件 PAC 运行 `arm64e` macOS 27.3
4. **ChatGPT 旧版私有附件**（可选）：
   - 会话里的 `elish-adt-v0.1.zip` ~ `elish-xnu-lab-v0.8.zip` 位于你的私人 ChatGPT Library，本机无法直接拉取；若需要合并其中内容，下载后放到本工作区即可。
