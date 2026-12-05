# xstudio-mcp

**让 AI 直接操作网易云音乐 X Studio：选歌手、写谱、填词、合成、导出。**
*An MCP server that lets an AI compose, edit, synthesize and export songs in NetEase Cloud Music X Studio.*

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
| `xstudio_compose` | 一句话成曲：歌词 + 旋律 `C4 D4 E4` + 节奏 → 工程并立即打开 |
| `xstudio_open_project` | 打开工程；对已打开的同名文件强制重载 |
| `xstudio_project_info` | 解码工程：曲速、拍号、调号、轨道、音符（位置以「拍」为单位） |
| `xstudio_set_notes` | 改写 / 追加某轨音符（显式音符，或歌词 + 旋律 + 节奏） |
| `xstudio_add_track` / `xstudio_remove_track` | 增删轨道（指定歌手） |
| `xstudio_set_tempo` | 曲速 / 拍号 / 调号 |
| `xstudio_export` | 云端合成并导出 MP3 / AAC / WAV（可指定格式、码率、采样率、声道、范围） |
| `xstudio_play` / `xstudio_stop` / `xstudio_save` | 播放、停止、保存 |
| `xstudio_screenshot` | 截图（`piano` 区域让 AI 自己"看"卷帘，可选） |

位置一律用**拍**（beat）；音高写 `C4` / `F#5` 或 MIDI 数字。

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

所以：**这条链路在运行时几乎不使用视觉**。唯一涉及像素的工具是 `xstudio_screenshot`，而且它只是搬运画面，不做 OCR、不做识别。删掉它，其余 14 个工具照常工作。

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
6. 只覆盖演唱轨 / 说唱轨；音频轨、人声分离、MIDI 转换等菜单功能未纳入。

## 合规

- 导出默认保留程序要求的 **AI 生成标识**；`ai_label=false` 选择的是程序自带的无标识版本，合规责任由调用方承担。
- 本项目不绕过任何授权、不破解、不分发厂商资源，只驱动你本机已授权的程序。
- 详见 [NOTICE.md](NOTICE.md)。

## 开发

```powershell
pip install -e ".[dev]"
python tests\test_units.py        # 纯逻辑：拍号换算、音名解析、音符解析（不需要程序，CI 跑这个）
python tests\test_protocol.py     # 起一个真的 MCP 进程，验证 15 个工具能握手、能调用
python tests\test_offline.py      # 工程读写、往返一致性（需要本机装有 X Studio）
python tests\test_e2e.py          # 端到端：成曲 → 打开 → 截图 → 导出（需要程序和登录）
```

想直接看 API 怎么用：[examples/compose_demo.py](examples/compose_demo.py)。

## 许可

代码 MIT。X Studio、网易云音乐及相关名称归其所有者，本项目仅作描述性使用。
