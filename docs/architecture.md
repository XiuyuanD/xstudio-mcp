# 逆向与实现笔记

这里记录"这个项目是怎么弄明白的"，以及每个关键结论背后能复核的证据。写给以后的维护者，也写给想照着做一个的人。

---

## 1. 工程文件是 protobuf

`.svip3` 用文本编辑器打开是乱码，但头几个字节 `0A ...` 很像 protobuf：

```
$ xxd -l 16 demo.svip3
00000000: 0a0e 120c ...            ← field 1 (version), length-delimited
```

**怎么确认的**：用 `protoc --decode_raw` 试解码，得到了与人耳可读结构完全对应的字段树（`tempo_list`、`beat_list`、`track_list`、`track_list[].value` 里是嵌套消息）。`track_list` 的元素是 `google.protobuf.Any`（`type_url` + `value`），这解释了为什么轨道内容要"再解一层"。

**描述符从哪来**：C++ 版 protobuf 会把 `FileDescriptorProto` 序列化进二进制供反射用。我们在 exe 里按 `0A <len> "<name>.proto"` 的特征扫描，再用严格的 wire-format 走查确定每个描述符的结束位置（字段号必须落在 FileDescriptorProto 允许的集合内，否则视为边界）。共抽到 7 个 `.proto`：

```
xstudio.proto            AppModel / SingingTrack / AudioTrack / Tempo / Beat ...
note.proto               Note（lyric / key_index / start_pos / width_pos / vibrato）
...
```

复现：`python tools/extract_descriptors.py --dump`

> 仓库不提交这些字节（见 `.gitignore`），因为它们是厂商二进制的衍生物。首次运行自动生成并缓存到 `%LOCALAPPDATA%\xstudio-mcp\descriptors.bin`。

**踩过的坑**：`type.proto` 依赖 `google/protobuf/source_context.proto`，而那份描述符没有被打包进 exe，直接 `pool.Add` 会报依赖缺失。解决办法是在建池时合成一个最小的 `SourceContext { string file_name = 1; }` 补上。代码里 `_build_pool()` 有注释。

---

## 2. 时间单位是 480 ticks/拍

一条 9600 ticks 的音符在卷帘上量得 1437 px，一个 4/4 小节的宽度是 287.9 px：

```
1437 px / 287.9 px = 4.99 bar   →   9600 ticks = 20 拍   →   480 ticks/拍
```

再用两个独立证据交叉验证：

- 程序自己的 1/8 网格步进是 240 ticks（1/8 拍 = 0.125 拍 × 480 = 60 ticks… 注意这里说的 1/8 是**小节**的八分之一，即 0.5 拍 = 240 ticks）。
- 新建工程的默认 `duration` 是 115200 = 240 拍 = 60 小节 @ 4/4，与界面上"60 小节"一致。

结论写进了 `model.TICKS_PER_BEAT = 480`。**任何与拍号相关的换算必须走 `ticks_per_bar(num, den)`**，不要用 `TICKS_PER_BAR` 硬折 —— 早期版本把 2/4 的 32 拍报成 8 小节，就是这个 bug。

---

## 3. 驱动界面：先试 UIA，不行再降级

程序是 Qt6 Widgets，Windows UIA 桥会把 `objectName` 暴露成 `AutomationId`，这些 id 跨会话稳定：

```
create_main_window.top_bar.export_btn_
create_main_window.xstudio__SaveTipsDialog.widget_2.widget_4.not_save_bt
```

**所以选择器以 `AutomationId` 为准，可见文字只作兜底**（很多标签是自绘的，`Name` 是空的）。

三个踩坑：

1. `pywinauto` 0.6.9 的 `UIAWrapper` 没有 `child_window()`，`build_condition()` 也不接受 `auto_id`。→ 自己写 DFS 遍历（`XStudio._walk()`）。
2. `Desktop.windows()` 在模态循环里会**挂死**（UIA 树遍历）。→ 改用 Win32 `EnumWindows` + `UIAElementInfo(hwnd)` 构造 wrapper。
3. 系统 `#32770` 文件对话框的 UIA 子树同样会挂。→ 打开工程改走**单实例转发**（把路径作为参数启动 exe，由 Qt 本地 socket 转发给已在跑的实例），彻底绕开文件对话框。

**标题的坑**：换工程后 Qt 复用同一个 accessible name（`X Studio3`），但窗口 caption 是对的。所以 `title()` 现在优先读 `GetWindowTextW`，否则"当前打开的是哪个工程"判断会失效，进而影响重载与导出匹配。

**最小化**：窗口最小化时客户区只有 237×39，任何坐标/截图操作都会错位。`ensure_visible()` 在截图和导出前先还原。

---

## 4. 导出链路

```
点 export_btn_ → ExportAudioSettingDialog
   ├─ file_name_edit    文件名
   ├─ cbox1  格式        MP3 / AAC / WAV
   ├─ cbox2  码率        192k bps
   ├─ cbox3  采样率      44.100 / 48.000 kHz
   └─ 单声道 / 立体声，全部 / 选中区域
点 post_bt → ExportHintDialog
   ├─ btn_2  直接导出（保留 AI 标识，默认走这条）
   └─ btn_1  导出无 AI 标识版本
轮询 file_path_label 得到输出目录 → 把产物移动到调用方要求的路径
```

**保存是异步的**：点完保存立刻读文件会读到旧内容，必须轮询 `os.path.getmtime`。

**点名工程不重载**：打开一个已经在编辑的工程是 no-op。所以 `open_project()` 在 basename 相同时会先打开一次 `_scratch.svip3` 再打开目标，强制重建。

---

## 5. 没有做的事

- 不做音频轨、人声分离、MIDI 转换（菜单里有，但没有可靠的无 UIA 路径）。
- 不做卷帘滚动 / 缩放：程序的滚动条没有稳定的 `AutomationId`，强行用坐标点击不可靠。长谱的核对方式是读数值，不是看截图。
- 不做 OCR：截图工具只把画面交给调用方，服务端不识别。**这条是有意的**——识别由调用方的模型负责，服务端保持确定性。

---

## 6. 复核清单

想验证某个结论，按这个顺序：

```powershell
python tools\extract_descriptors.py --dump          # 描述符能否抽出、包含哪些 .proto
python tests\test_offline.py                        # 工程读写 / 拍号 / 叠音 / 往返
python tests\test_protocol.py                       # MCP 握手与工具清单
python -c "from xstudio_mcp import service; print(service.status())"
```
