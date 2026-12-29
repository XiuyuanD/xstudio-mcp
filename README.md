# xstudio-mcp

**让 AI 直接操作网易云音乐 X Studio：选歌手、写谱、填词、合成、导出。**
*An MCP server that lets an AI compose, edit, synthesize and export songs in NetEase Cloud Music X Studio.*

基于 [XiuyuanD/xstudio-mcp](https://github.com/XiuyuanD/xstudio-mcp) 扩展。以下四个工具直接读写本地工程，调用示例见 [MIDI 导入](#从-fl-studio-导入-midi)、[音高](#音高)、[演唱参数](#演唱参数) 和 [WAV 伴奏](#wav-伴奏)。

[![CI](https://github.com/XiuyuanD/xstudio-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/XiuyuanD/xstudio-mcp/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776ab.svg)](pyproject.toml)
[![Platform](https://img.shields.io/badge/platform-Windows-0078d4.svg)](#requirements)

> [!IMPORTANT]
> 非官方项目，不包含 X Studio 的任何代码或资源；需要你本机已安装正版程序。详见 [NOTICE.md](NOTICE.md)。

---

## 为什么做这个

X Studio 是个很好听的歌声合成软件，但它**没有公开 API、没有批处理、没有脚本接口**。想让 AI 帮你写一首歌，卡点不是"AI 会不会写旋律"，而是"写完怎么让它唱出来"。

这个 MCP 把这条链路补齐：

```
AI：写旋律 + 歌词  →  MCP：写工程文件 + 驱动程序  →  X Studio：合成  →  导出 MP3/WAV
```

AI 不需要会点鼠标，也不需要看屏幕。

## 能力总览

| 工具 | 作用 |
|---|---|
| `xstudio_status` | 程序是否在跑、当前工程、可见对话框、最近提示 |
| `xstudio_list_singers` | 本机可用的 AI 歌手（名称 → id / 颜色） |
| `xstudio_create_project` | 建工程：多轨、歌手、音符或「歌词 + 旋律」 |
| `xstudio_import_midi` | 将一个 MIDI 轨道写为新演唱轨，支持新建工程或追加，默认同步速度和拍号 |
| `xstudio_compose` | 一句话成曲：歌词 + 旋律 `C4 D4 E4` + 节奏 → 工程并立即打开 |
| `xstudio_open_project` | 打开工程；对已打开的同名文件强制重载 |
| `xstudio_project_info` | 解码工程：曲速、拍号、调号、轨道、音符（位置以「拍」为单位） |
| `xstudio_set_notes` | 改写 / 追加某轨音符（显式音符，或歌词 + 旋律 + 节奏） |
| `xstudio_set_pitch_curve` | 按拍写音分偏移、绝对滑音、定频颤音，或清空手工音高 |
| `xstudio_set_vocal_params` | 一次编辑或清空多条演唱参数曲线，使用工程原始字段名和值 |
| `xstudio_add_audio_track` | 追加引用本地 WAV 的伴奏轨，可设起拍与增益 |
| `xstudio_add_track` / `xstudio_remove_track` | 增删轨道（指定歌手） |
| `xstudio_set_tempo` | 曲速 / 拍号 / 调号 |
| `xstudio_export` | 云端合成并导出 MP3 / AAC / WAV（可指定格式、码率、采样率、声道、范围） |
| `xstudio_play` / `xstudio_stop` / `xstudio_save` | 播放、停止、保存 |
| `xstudio_screenshot` | 截图（`piano` 区域让 AI 自己"看"卷帘，可选） |

位置一律用**拍**（beat）；音高写 `C4` / `F#5` 或 MIDI 数字。

## 从 FL Studio 导入 MIDI

在 FL Studio 导出标准 MIDI 文件，调用 `xstudio_import_midi` 时传入以下参数。只需本机已安装 X Studio 或已有描述符缓存，导入过程离线完成。

```json
{
  "midi_path": "C:/music/lead.mid",
  "project_path": "C:/music/song.svip3",
  "singer": "洛天依",
  "lyrics": ["晚", "风", "轻", "轻"],
  "sync_tempo": true
}
```

- `track_index` 从 0 起算，包括指挥轨。省略时自动选第一个有正力度音符的轨道。每次调用只新增一条演唱轨。
- `singer` 默认洛天依。`lyrics` 传字符串时忽略空白逐字分配，传列表时每项占一个音。缺词或空项用「啦」，多余的词忽略。
- 时间按绝对起止点折算到每四分音符 480 tick。保留休止，遇重叠截短前音，折算后同时起音保留最后触发的音。按处理后的顺序填词。
- 默认同步 MIDI 中存在的速度表和拍号表，**影响工程内所有轨道**。传 `sync_tempo: false` 可保留原工程时序。新工程缺省为 120 BPM、4/4。小节中途变拍时会提示关闭同步，暂不支持 SMPTE 时间码。
- 目标不存在时新建，已存在时追加。先保存界面中的修改，导入后重新打开工程。工具返回源轨号 `track_index`、目标轨号 `project_track_index`、音符数 `note_count`、截短数 `trimmed_notes` 和同起点舍弃数 `dropped_notes`。

执行 `python examples/import_midi_demo.py` 会在 `out/` 的独立子目录生成一对 MIDI 和工程文件，并通过 MCP 读回核对 28 个音符。可在 X Studio 中手动打开生成的工程。

## 调整人声并对照伴奏

这三个工具直接编辑已有的 `.svip3`。先保存界面中的修改，编辑后用 `xstudio_open_project` 重载。轨道、片段编号均从 0 开始。可用 `xstudio_project_info` 核对每个片段的 `curve_points` 点数和伴奏路径。

### 音高

以下参数让 `xstudio_set_pitch_curve` 在第 2 拍至第 3 拍之间从低 35 音分平滑回到谱面音高，并叠加 5 Hz、深度 16 音分的颤音。拍数从工程开头的 0 起算。

```json
{
  "path": "C:/music/song.svip3",
  "track_index": 0,
  "pattern_index": 0,
  "start_beat": 2,
  "end_beat": 3,
  "points": [{"beat": 2, "value": -35}, {"beat": 2.25, "value": 0}],
  "mode": "offset_cents",
  "interpolation": "cosine",
  "vibrato_rate_hz": 5,
  "vibrato_depth_cents": 16
}
```

- 区间含起点、不含终点。控制点用工程绝对拍，按时间递增，允许最后一个点恰好落在终点。未覆盖的两端保持最近控制值。省略两端时作用于整个片段的播放范围。
- `mode="offset_cents"` 以每个音符的谱面音高为基准，100 音分等于一个半音。`mode="midi"` 使用连续 MIDI 音高，比如 60 到 62 可画出跨音滑音。两种模式均保留休止。插值可选 `linear` 或 `cosine`。
- 仅设置正的 `vibrato_depth_cents` 可围绕谱面音高颤动。传 `clear=true` 时不要同时传控制点或颤音深度。指定区间仅清该段，省略区间清空整个片段的手工音高，交由 X Studio 自动处理。

### 演唱参数

调用 `xstudio_set_vocal_params` 时，`params` 可同时写多条线。示例按原始值调节音量。

```json
{
  "path": "C:/music/song.svip3",
  "start_beat": 0,
  "end_beat": 1,
  "interpolation": "linear",
  "params": {"edited_volume_line": [{"beat": 0, "value": 0.8}, {"beat": 1, "value": 1}]}
}
```

每项为控制点列表，传空列表清除该线指定区间，省略区间则清除整条线。只接受下表中的原始字段名，值按原始 float 写入。工具不写入 `merge_*`，也不做百分比或 dB 换算。

| `SingingPattern` 字段 | X Studio 中文界面 | 验证结果 |
|---|---|---|
| `edited_volume_line` | 音量 | 单独画一笔，仅此线新增 1,112 个节点 |
| `edited_energy_value_line` | 力度 | 单独画一笔，仅此线新增 1,202 个节点 |
| `edited_power_line` | 未确认 | 仅确认字段存在 |
| `edited_ap_coef_line` | 未确认 | 仅确认字段存在 |
| `edited_spec_trans_coef_line` | 未确认 | 仅确认字段存在 |

验证时在 Windows 客户端新建空工程，使用何畅轨道。每次从空白曲线开始，单独手绘并保存，再与空工程逐字段比较。节点数随笔画长度变化。实测小冰和何畅的编辑菜单只列出「力度」和「音量」。其他版本或歌手可能不同，未验证的字段请先在工程副本上试用。

### WAV 伴奏

调用 `xstudio_add_audio_track` 时传入以下参数。工程引用 WAV 的绝对路径，移动 WAV 后引用会失效。支持普通 RIFF/WAVE 的 PCM 和 IEEE float（含对应的 extensible 子类型）。长度根据音频采样帧数和工程速度表计算，起拍必须非负。轨道增益沿用 LibreSVIP 的 dB 约定，与演唱参数原始值分开。

```json
{"path": "C:/music/song.svip3", "wav_path": "C:/music/backing.wav", "start_beat": 0, "volume_db": -6}
```

## 快速开始

**要求**：Windows 10/11、Python 3.10+、已安装并登录 X Studio（合成需要联网与账号）。

```powershell
pip install -e .
# 或者只装依赖、用 python -m xstudio_mcp.server 启动
```

注册到 MCP 客户端（任何支持 stdio 的客户端都一样）：

```json
{
  "mcpServers": {
    "xstudio": {
      "command": "python",
      "args": ["-m", "xstudio_mcp.server"]
    }
  }
}
```

然后就可以对 AI 说：

> 用小冰唱《测试》，旋律 C4 D4 E4 G4，节奏 1 1 1 1，速度 100，导出 WAV 到 `D:\out\demo.wav`

对应的工具序列是 `xstudio_compose` → `xstudio_export`，全程不用你碰鼠标。

## 工作方式

**工程文件是唯一事实来源，程序只负责合成与导出。**

| 环节 | 通道 |
|---|---|
| 读工程 | 直接解析 `.svip3` 的 protobuf 字节（音符、音高、时值、速度、拍号） |
| 写工程 | protobuf 序列化后落盘，不经过界面 |
| 驱动程序 | UIA 的 `AutomationId` 树 + Win32 消息 + 键盘（菜单、导出对话框、单实例转发） |
| 导出 | 点按钮 → 等对话框 → 读控件文字定位输出目录 → 移动文件 |
| 截图（可选） | `PrintWindow` + PIL 裁剪，只把画面**交给调用方**，服务端不做任何识别 |

唯一涉及像素的工具是 `xstudio_screenshot`。它只返回画面，其余工具均可独立工作。

## 工程格式要点

- `.svip3` 是 **protobuf**，根消息 `xstudio.proto.AppModel`，轨道用 `google.protobuf.Any` 包 `SingingTrack` / `AudioTrack`。
- **480 ticks = 1 拍**（MIDI PPQ）。4/4 一小节 1920 ticks，2/4 一小节 960 ticks。
- 音高 `key_index` 就是 MIDI 编号（C4 = 60）。速度字段是 `BPM × 100`。
- 客户端**不带**描述符文件：首次运行会从你本机的 X Studio 可执行文件里把 protobuf 描述符抽出来，缓存到 `%LOCALAPPDATA%\xstudio-mcp\descriptors.bin`。推理细节见 [docs/architecture.md](docs/architecture.md)。

## 已知限制

1. **合成需要登录且联网**：歌声由 `xstudio-api.music.163.com` 生成，离线导出会失败。
2. **导出要过两次程序弹窗**（设置 + AI 标识告知），本项目已自动处理；一首歌约 5–20 秒。
3. **原生文件对话框不可用 UIA**（系统 `#32770` 子树会阻塞），所以"打开 / 另存为"走命令行转发与键盘输入。
4. **界面上的手工改动不会被感知**，除非先保存再读文件。
5. 截图只覆盖当前视口（约 4–8 小节）；长谱请用 `xstudio_project_info` 的数值核对，不要凭截图判断"谱是空的"。
6. MIDI 导入只提取单轨音符、速度与拍号。伴奏请另用 WAV 工具追加。暂不提供音频裁切和人声分离。

## 合规

- 导出默认保留程序要求的 **AI 生成标识**；`ai_label=false` 选择的是程序自带的无标识版本，合规责任由调用方承担。
- 本项目不绕过任何授权、不破解、不分发厂商资源，只驱动你本机已授权的程序。
- 详见 [NOTICE.md](NOTICE.md)。

## 开发

本地生成的描述符及 Schema 文档、`out/` 下的工程、音频和截图以及 `tests/*_report.txt` 请留在本机。工程和报告可能包含个人目录或伴奏的绝对路径。提交前用 `git diff --cached` 检查文本和路径。运行端到端测试前请先保存并关闭正在编辑的工程，测试会切换 X Studio 当前工程。

```powershell
pip install -e ".[dev]"
python tests\test_units.py        # 纯逻辑：拍号换算、音名解析、音符解析（不需要程序，CI 跑这个）
python tests\test_protocol.py     # 实际 MCP 握手、19 个工具注册、新工具参数结构及错误处理
python tests\test_offline.py      # 工程读写、往返一致性（需要本机装有 X Studio）
python tests\test_e2e.py          # 建谱、写曲线、加测试 WAV、打开、截图、导出（需要程序和登录）
```

想直接看 API 怎么用：[examples/compose_demo.py](examples/compose_demo.py)。

## 许可

代码 MIT。X Studio、网易云音乐及相关名称归其所有者，本项目仅作描述性使用。
