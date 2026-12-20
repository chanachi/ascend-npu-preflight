# ascend-npu-preflight

一个只读的昇腾 NPU 环境预检工具。用同一套字段对比两次环境观测，找出需要重新核验的版本。只依赖 Python 3.9+ 标准库。离线示例可在 macOS 或 Linux 上运行，设备查询面向已安装 `npu-smi` 的 Linux 环境。

## 先看一次离线对比

在项目根目录执行下面的命令。示例是合成数据，`99.x` 版本仅用于展示，不能作为真实设备的推荐配套。

```sh
python3 -I -B ascend_preflight.py --sample examples/complete.json --baseline examples/baseline.json
```

```text
MATCH
source=offline driver_firmware=OK
soc=Ascend910B3 revision=V9 driver=99.1.0 firmware=99.2.0.1.0 toolkit=99.3.0
inventory_sha256=edce9f21cba1c10a387e6485fb81b0fce7fd816828188c7e208faa9eb8a44ced
runtime=NOT VERIFIED  inference=NOT VERIFIED
```

将 `complete.json` 换成 `missing.json` 可看到固件缺失，换成 `changed.json` 可看到仅固件发生变化。加 `--json` 输出结构化结果。

| 状态 | 退出码 | 如何处理 |
| --- | ---: | --- |
| `MATCH` | 0 | 五个字段与所给基线一致，设备报告驱动与固件配套为 OK。仅说明此次比对一致 |
| `INVALID_INPUT` | 2 | 检查参数、系统、文件大小、编码及基线格式 |
| `INCOMPLETE` | 3 | 查看 `missing`。缺项、格式无法识别、设备不符或查询失败会产生 `UNKNOWN` |
| `RECHECK` | 4 | 查看 `changed`，对变化项重新核验 |
| `CONFLICT` | 5 | 设备报告驱动与固件不配套，优先检查这两项 |
| `INVENTORY_ONLY` | 6 | 数据完整但未指定基线，仅供盘点 |

存在多个问题时优先报告冲突，其次是缺项，然后是变化。JSON 会保留已知的变化项和缺项。

## 在授权的 Linux 设备上查询

先用 `npu-smi info -l` 查设备编号，根据目标设备资料选择计算芯片编号。下面的 0 是示例。无需提权，工具不执行安装、配置、模型转换或推理。

```sh
python3 -I -B ascend_preflight.py --device 0 --chip 0 --json
```

1. 在 `/usr/local/sbin`、`/usr/local/bin`、`/usr/bin` 依次查找 `npu-smi`。请在可信的系统环境运行。每条查询超时为 5 秒。
2. 用 `info -t board -i 0` 获取设备报告的驱动、固件及其配套标记。用 `info -t board -i 0 -c 0` 获取芯片名称和修订。仅识别英文标签、明确的设备和芯片编号，以及 `Chip Type` 为 `Ascend` 的芯片。部分型号没有 `Compatibility` 字段，报告会保留未知状态。
3. 在 `/usr/local/Ascend` 和 `~/Ascend` 的 `ascend-toolkit/latest`、`cann`、`cann/latest` 目录中查找 `<arch>-linux/ascend_toolkit_install.info`，读取 `version`。自动识别 aarch64 和 x86_64。找不到唯一文件时，可显式传入 `--toolkit-info` 和实际文件路径。安装记录只表示该文件声明的 Toolkit 版本。

## 如何建立对比基线

核实设备组合后，把核实过的五个字段单独保存为与 [baseline.json](examples/baseline.json) 同结构的本地 JSON 文件，再用 `--baseline` 指向该文件。请将真实基线和报告保存在仓库外。输入文件须为 UTF-8 普通文件，最大 64 KiB。

`inventory_sha256` 对五个字段按键名排序、去除 JSON 分隔空格后计算。缺少任一字段时不生成摘要。摘要用于对比版本，不包含设备唯一标识，也不证明来源可信。结果不能用作厂商支持证明或自动准入依据。

## 数据与验证边界

- 离线模式仅读取指定样本与可选基线，无需联网。原始示例中设备和芯片编号都固定为 0。
- 报告仅保留格式检查后的字段和比对结果。工具不会输出原始命令回显、序列号、设备编号、主机名、安装路径或命令错误内容。实际版本组合仍可能具有识别性，对外分享前请复核。
- 此项目仅做环境预检。确认实际运行库、模型执行和输出正确性需要额外的推理证据。这里始终显示 `NOT VERIFIED`。
- 本仓库的测试使用合成样本和模拟命令。运行 `python3 -B -m unittest discover -s tests -v` 即可离线验证。

## 字段参考

- [华为 npu-smi 芯片信息查询](https://www.hiascend.com/doc_center/source/zh/Atlas%20200I%20A2/23.0.RC3/re/npu/npusmi_009.html)
- [华为驱动及固件版本查询](https://www.hiascend.com/doc_center/source/en/CANNCommunityEdition/910/softwareinst/instg/instg_0064.html)
- [CANN 8.3 Toolkit 安装信息](https://www.hiascend.com/document/detail/zh/CANNCommunityEdition/83RC1/softwareinst/instg/instg_0064.html) 和 [CANN 8.5 Toolkit 安装信息](https://www.hiascend.com/doc_center/source/zh/canncommercial/850/softwareinst/instg/instg_0064.html)

## 许可

[MIT](LICENSE)
