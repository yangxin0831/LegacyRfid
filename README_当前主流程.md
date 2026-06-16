# LegacyRfid 发布版主流程

## 推荐入口

- `安装依赖.bat`: 安装 Python 画图/处理依赖。
- `诊断.bat`: 检查 reader 网络、SDK 连接、天线和读标签状态。
- `采集_港版_27.bat`: 采集 HK reader `192.168.1.27` 的固定频点数据。
- `采集_美版_206.bat`: 采集 US/FCC reader `192.168.1.206` 的跳频数据。
- `处理已有数据_相位跳变.bat`: 对已有 `legacy_tags_*.tsv` 做相位跳变处理并输出图。

## 常用查看

- `看图_全开.bat`: 跟随最新原始 TSV，显示 raw/processed phase residual、RSSI、Doppler。
- `看图_固定窗.bat`: 固定时间窗查看最新 TSV。
- `看图_相位RSSI.bat`: 只查看相位和 RSSI。

## 核心文件

| 文件 | 作用 |
|---|---|
| `Program.cs` | Octane SDK 采集程序，输出原始 `legacy_tags_*.tsv` |
| `run_reader_live_phasehop.ps1` | 统一采集入口，负责启动 reader 采集并打开实时处理图 |
| `diag.ps1` | reader 诊断脚本 |
| `rfid_phasehop.py` | MATLAB 风格相位跳变处理核心 |
| `rfid_live_process.py` | 实时/离线处理原始 TSV，输出 `*_phasehop.tsv`、summary 和预览图 |
| `rfid_reference_diff.py` | 参考标签建模，自动计算目标 tag - 参考 tag 的差分特征 |
| `phase_scope.py` | 通用原始数据查看器 |
| `requirements.txt` | Python 依赖 |

## 相位显示

画图层默认按 `antenna + EPC + channel_mhz` 独立做反相位 residual 显示，能够处理多个标签同时存在时的 `0/2pi` 绕卷和 `pi` 反相位跳变。原始数据和 `*_phasehop.tsv` 的数值不会被画图显示逻辑改写。

需要查看传统圆残差时可使用：

```powershell
python .\phase_scope.py --phase-mode channel-residual
```

需要查看原始包裹相位时可使用：

```powershell
python .\phase_scope.py --phase-mode raw
```

## 输出文件

一次采集会生成：

| 文件 | 含义 |
|---|---|
| `legacy_tags_<time>_<label>.tsv` | 原始采集数据 |
| `legacy_tags_<time>_<label>_phasehop.tsv` | 加入相位跳变处理字段后的数据 |
| `legacy_tags_<time>_<label>_phasehop_summary.tsv` | 每个 tag/天线/channel 的统计指标 |

`*_phasehop.tsv` 新增列：

| 列 | 含义 |
|---|---|
| `phase_processed_radians` | MATLAB 风格 phase-hop 处理后的相位 |
| `phase_raw_residual_radians` | 原始相位 circular residual |
| `phase_processed_residual_radians` | 处理后相位 circular residual |
| `phasehop_changed` | 该点是否被 `+pi/-pi` 修正 |
| `phasehop_group` | `antenna/EPC/channel` 分组标签 |

## 命令行示例

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\run_reader_live_phasehop.ps1 -Profile US -Reader 192.168.1.206 -Antennas 1 -Seconds 60
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\run_reader_live_phasehop.ps1 -Profile HK -Reader 192.168.1.27 -Antennas 1,2 -Seconds 30
```

```powershell
python .\rfid_live_process.py --file .\output\legacy_tags_xxx.tsv --save-plot .\output\phasehop_preview.png --window 0
```

参考标签差分分析：

```powershell
python .\rfid_reference_diff.py --file .\output\legacy_tags_xxx_phasehop.tsv --reference 2915 --targets 2515 --label flex
```

差分分析会在同一 `antenna_port + channel_mhz` 内按最近时间戳对齐目标标签和参考标签，输出 `*_refdiff.tsv` 与 `*_refdiff_summary.tsv`。主要指标包括：

- `phase_diff_residual_rms_rad`: 目标-参考相位差 residual RMS。
- `rssi_diff_mean_db` / `rssi_diff_std_db`: 目标-参考 RSSI 差的均值和波动。
- `doppler_diff_abs_mean_hz`: 目标-参考 Doppler 差的平均绝对值。
- `delta_time_mean_ms` / `delta_time_p95_ms`: 匹配时间差，用于检查多标签轮询对齐质量。
