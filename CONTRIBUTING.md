# 贡献指南

感谢关注 Daypick。外部开发者请通过 Pull Request 参与贡献。

## Pull Request 目标分支

外部贡献的 Pull Request 仅提交到 `develop` 分支，请勿向 `main` 提交。创建 PR 时，请确认目标仓库为 `ltfishchan/Daypick`，目标分支（base）为 `develop`。如果误选了 `main`，请将 PR 的目标分支改为 `develop`。

## 提交流程

Fork 本仓库，从 `develop` 创建自己的工作分支并完成修改。将分支推送到自己的 Fork，然后向本仓库的 `develop` 创建 Pull Request。

请在 PR 中说明变更内容、原因和测试情况；涉及界面变化时，可附上截图。请配合维护者审查并根据反馈更新 PR；是否合并由维护者决定。

## PR 自动检查

[PR checks](.github/workflows/pr-checks.yml) 在 PR 创建、更新提交、重新打开或编辑时检查合并结果，目标分支为 `main` 或 `develop`。同一 PR 只保留最新运行。四项检查独立执行，请逐项确认结果。

- **密钥**。Linux 使用 [Gitleaks 8.30.1](https://github.com/gitleaks/gitleaks/releases/tag/v8.30.1) 的默认规则检查跟踪文件，执行前核对压缩包 SHA-256。扫描根目录位于检出目录外，忽略行内放行注释，日志启用脱敏。范围不含提交历史，也不替代本地的个人信息、工作区和备份检查。
- **macOS**。运行 `make test`、`make check-live`、`make test-package` 并构建验证应用。
- **跨平台**。在 macOS 运行 `make test-windows` 和 `make check-windows`，验证 Swift 与 C# 互通和 Windows x64 构建。
- **Windows**。运行 .NET 测试、自包含 Release 构建和真实窗口的 WPF、DPAPI 冒烟测试。若桌面限制窗口宽度低于 1064 DIP，冒烟测试在窗口内缩放同一套 WPF 内容，仍检查宽屏、窄屏和双栏恢复。

两个 .NET 作业使用预装的 .NET 10 SDK。[构建脚本](windows/Native/build.sh) 按每次构建的实际参数从 nuget.org 还原并审计直接和传递依赖，低危及以上已知漏洞和还原警告均阻断构建。还原成功后立即用相同参数执行 `--no-restore` 构建。

工作流只请求仓库内容读取权限，不保留检出凭据，不引用仓库密钥。PR 可以修改工作流及构建脚本，评审时请核对这些变更及外部工具的版本和摘要。
