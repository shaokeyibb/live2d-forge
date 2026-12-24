# Live2D Forge

**给 AI Agent 用的 Live2D 工具箱：调模型、修口型、录表演。**

装好以后，用平常的话告诉 Claude Code、Codex 或 Cursor 你想要什么。Agent 会自己执行命令、查看渲染结果、发现不对再改。

适合 VTuber、Live2D 模型师和开发者。它是一个命令行工具，以 Agent Skill 的形式安装。

[English](README.md) | 简体中文

![同一段表演：录制原样，以及修正口型和表情之后](docs/images/perform.webp)

## 功能

- **调模型**：动作幅度、网格、变形器、关键形状、参数、物理、表情、贴图
- **修口型**：对着录音重排口型、加上表情，不用重录
- **录表演**：录下 VTube Studio 的全部动作和麦克风，录完还能改，导出透明背景的视频
- **找问题**：缺失的文件、错误的数据、折叠的网格、停不下来的物理
- **看效果**：渲染任意姿势和特写，对比两个版本，在浏览器里实时预览
- **做模型**：给分层 PSD 绑定，或从一张立绘做到模型（实验性）

支持 `.model3.json`、`.moc3` 和 `.cmo3`，最高到 Cubism 5.0。

## 安装

```sh
npx skills add shaokeyibb/live2d-forge
```

需要先安装 [uv](https://docs.astral.sh/uv/)。

## 使用

直接对 Agent 说：

- “转头幅度太大，头发晃得太久，收一收。”
- “检查一下我的 Live2D 模型，把不对的地方给我看。”
- “录下我在 VTube Studio 里的表演，修正口型，我笑的时候换成开心的表情。”

原来的模型不会被改动，所有修改都在副本里进行。

## 参与开发

见 [CONTRIBUTING.md](CONTRIBUTING.md) 和[路线图](docs/ROADMAP.md)（英文）。

## 许可

[GPL-3.0](LICENSE)。与 Live2D Inc. 无关。Cubism Core 会在首次使用时从 Live2D 官网下载，适用[其自身的许可协议](https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html)。

<sub>演示：桃濑日和，动作数据为合成。This content uses sample data owned and copyrighted by Live2D Inc. The sample data are utilized in accordance with terms and conditions set by Live2D Inc. This content itself is created at the author's sole discretion.</sub>
