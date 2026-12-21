# 贡献指南

感谢关注 Daypick。外部开发者请通过 Pull Request 参与贡献。

## Pull Request 目标分支

外部贡献的 Pull Request 仅提交到 `develop` 分支，请勿向 `main` 提交。创建 PR 时，请确认目标仓库为 `ltfishchan/Daypick`，目标分支（base）为 `develop`。如果误选了 `main`，请将 PR 的目标分支改为 `develop`。

## 提交流程

Fork 本仓库，从 `develop` 创建自己的工作分支并完成修改。将分支推送到自己的 Fork，然后向本仓库的 `develop` 创建 Pull Request。

请在 PR 中说明变更内容、原因和测试情况；涉及界面变化时，可附上截图。请配合维护者审查并根据反馈更新 PR；是否合并由维护者决定。

## PR 自动检查

[PR checks](.github/workflows/pr-checks.yml) 检查以 `develop` 或 `main` 为目标的 PR 合并结果。外部贡献仍请提交到 `develop`。创建、重新打开、推送新提交或编辑 PR 都会启动检查。编辑包括只改标题、描述和改投这两个目标分支。同一 PR 共用一个并发组，新一轮会取代尚未结束的上一轮。不同 PR 互不取消。

先在 Linux 上运行文件扫描及其回归测试。通过后并行执行以下检查。若扫描失败或意外跳过，未取消的下游任务会在检出前明确失败，防止同名任务因跳过而显示成功。两个涉及 .NET 的任务都从运行器预装的 SDK 中选择 10.0 系列。

| 运行环境 | 检查内容 |
| --- | --- |
| macOS | `make test`、`make check-live`、`make test-package` 和 `bash macos/build.sh --app-only "$RUNNER_TEMP/app"`，覆盖原生功能、同步、更新、预览、打包逻辑和应用校验 |
| macOS 上的 Windows 兼容性测试 | `make test-windows` 检查打包逻辑、数据、模拟同步、Swift 与 C# 双向备份和签名兼容性。`make check-windows` 交叉编译并检查 x64 架构、WPF 依赖及禁止的浏览器运行文件 |
| Windows x64 | 用 NuGet 审计依赖，运行 .NET 测试并构建自包含 Release。单独用 `DaypickSmoke=true` 编译并运行 `DaypickSmoke.dll`，在临时工作区检查三种语言下四页的实际内容、检查器、编辑持久化和 DPAPI。仅冒烟构建会向测试入口传递按钮异常 |

### 安全检查范围

- 在仓库根目录运行 `python3 -IB .github/ci/check_tree.py` 可扫描当前 Git 索引。CI 先核对合并提交的第一父提交和事件中的目标分支 SHA，再扫描合并结果的全部跟踪文件，包括未改动文件。本地未暂存的修改和未跟踪文件不在索引中。运行 `python3 -IB .github/ci/test_check_tree.py` 可用临时索引验证检测与日志脱敏。
- 文件规则源自 Daypick 本地提交钩子，按路径和匹配内容的摘要限定测试样本例外。检查文件名和内容中的常见令牌、私钥、明文授权信息、部分个人邮箱、Windows 和 macOS 本机路径、开发团队标识、工作区和备份文件，包括 Windows 的 `workspace.dat` 和写入临时文件。识别完整的环境变量和 GitHub Actions 密钥引用，包括 YAML 单引号内的索引写法，不读取引用值。检查 `NuGet.Config` 和具有相关 XML 结构的自定义配置文件。`ClearTextPassword` 仅允许空值或完整的 `%NAME%` 环境变量引用。支持 gzip 和带 BOM 的 UTF-16。单文件原始或 gzip 解压后超过 16 MiB、无法读取、索引冲突或含子模块时检查失败。报告仅给出文件序号、问题类别及可用的行号。可在相同快照下用 `git ls-files | cat -n` 在本机定位。
- Windows 对 `windows/Native/*/*.csproj` 逐项进行 Debug 构建，再分别检查 win-x64 自包含 Release 和 Debug 冒烟配置。两个涉及 .NET 的 CI 任务均通过 `windows/Native/build.sh` 指定独立的 nuget.org 包源和漏洞源，按实际构建属性强制还原。每次还原成功后立即以相同属性执行 `dotnet build --no-restore`，避免共享资产文件被下一配置覆盖。直接和传递依赖的已知漏洞从低危起阻断，还原警告（含漏洞数据获取失败）按错误处理。

### 信任边界

- 工作流仅使用 `pull_request` 和 GitHub 托管运行器。只授予 `contents: read`，固定官方检出操作的完整提交 SHA，不保留 Git 凭据，不引用仓库密钥，不发布产物。签名测试只用临时测试密钥。
- 扫描器和测试从目标分支的指定提交提取到临时目录。只有两者都尚未引入时，才从合并提交提取并核对工作流内固定的两个 SHA-256 摘要。读取失败、只缺一个文件或摘要不符均会阻断。若扫描器有改动，先用原有测试验证新版，再执行 PR 自带的扫描与测试。
- PR 可以修改工作流本身，包括触发条件、权限、摘要和检查步骤。仓库内的工作流无法保证自身不被绕过。评审时请单独检查工作流、扫描器、测试例外、构建脚本及依赖配置。若需要强制执行，应在 PR 无法修改的受控位置维护必需工作流，并限制敏感凭据的使用。不要给执行 PR 内容的任务增加写权限或密钥。
- 扫描不遍历提交历史，不验证提交身份，不递归解包任意归档，也不覆盖所有敏感信息或业务逻辑问题。NuGet 审计限于还原得到的依赖和已发布的漏洞数据，项目条件、MSBuild 逻辑及抑制项仍需审查。保留本地提交前的全量扫描和身份检查。
