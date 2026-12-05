# 贡献指南

感谢你愿意帮忙。这是个**反向工程 + 桌面自动化**项目，所以有几条约定比一般仓库更严格。

## 环境

```powershell
git clone https://github.com/3253473591/xstudio-mcp
cd xstudio-mcp
pip install -e ".[dev]"
```

需要 Windows + 已安装并登录 X Studio 才能跑端到端测试；纯工程读写的测试不需要程序在跑。

## 测试

| 命令 | 需要程序 | 说明 |
|---|---|---|
| `python tests\test_units.py` | 否 | 拍号换算、音名解析、音符解析（纯逻辑） |
| `python tests\test_protocol.py` | 否 | 起真的 MCP 进程，验证工具清单与握手 |
| `python tests\test_offline.py` | 是 | 工程读写、叠音、往返一致性 |
| `python tests\test_e2e.py` | 是 | 成曲 → 打开 → 截图 → 导出 |

改动了 `model.py` / `service.py` 请至少跑前三个。CI 跑前两个，第三个在 CI 上会自动跳过（没有安装 X Studio）。

## 硬约束

1. **不提交厂商产物**：`xstudio_mcp/proto/descriptors.bin`、任何从 exe 抽出的二进制、程序自带的音频/模型/图片，一律进 `.gitignore`。
2. **服务端不做图像识别**：截图工具只负责搬运画面。不要引入 OCR、模板匹配、视觉模型——确定性由调用方负责。
3. **不硬编码本机路径**：程序路径走 `xstudio_mcp/paths.py` 的发现逻辑（`XSTUDIO_EXE` 环境变量可覆盖）。
4. **选择器用 `AutomationId`**，不要用坐标点击或可见文字匹配（自绘控件 `Name` 常为空）。
5. **一轨一声部**：写工程时同一条轨内不允许两个音同时发声；有多声部需求就多开轨（`service` 里已有区间划分的写法可参考）。

## 提交信息

用一句话说清"改了什么、为什么"，例如：

```
model: 小节数改为按拍号计算，修 2/4 工程报 8 小节的问题
ui: 标题优先读 GetWindowTextW，修复换工程后认不出当前文件
```

## 新增工具的检查表

- [ ] `server.py` 里加 `@server.tool(description=...)`，描述里写清前置条件（例如"工程必须已打开"）
- [ ] 失败路径返回结构化错误，不要抛异常穿透到 MCP 层（用 `_wrap` / `_err`）
- [ ] `README.md` 的工具表同步更新
- [ ] 至少一条离线测试覆盖它的纯逻辑部分
