# 评价证据完整性审查

供独立的消费履约、评价调查及评分复核人员使用的本地工具。使用合成商家、消费者代号及文本。评分受履约凭据、按条裁决与申诉决定约束，相似文本和星级只是调查线索。系统没有线上平台接入、发帖或账号创建功能。

## 使用与验收

运行环境为 Python 3.11.2，使用标准库和 SQLite。

```sh
python3 -m reviewguard --help
python3 -B -m unittest discover -s tests -v
python3 -m compileall -q reviewguard
python3 -B -m reviewguard.demo
```

演练为三个已核验消费主体接收评价。相似度达到复核要求时评分保持原值，审查员依据单条独立核验排除一项。经独立申诉复核后恢复，并以历史游标核实先后发布的两种评分。随后在两案上登记跨案关联、合并调查范围，因来源证据不再适用而局部复核并重新分开，同时核对另一案原裁决未变。

## 实际办理

`init` 创建新的私有工作目录和 SQLite 库。参数 `--input` 读取 UTF-8 JSON。除离线核验、初始化及来源密钥工具外，通过 `--actor` 指定经办。数据库目录仅交给受信本地运行者，角色和范围用作业务授权。只读命令可用 `--output` 写入尚不存在的文件。

- 管理员通过 `add-shop`、`add-member` 和 `install-policy` 登记商家、角色和实名组织关系。审查及评分口径保留版次。
- 独立经办使用 `register-delivery` 登记实际履约，`receive-review` 或 `receive-batch` 接收评价。评价可有独立消费凭据。相同凭据只能绑定自己商家、服务和主体的一条评价。
- 受控来源可通过 `make-source-key` 生成私有共享密钥，安全地复制到相应本地端，管理员凭承诺登记来源。来源使用 `seal-source` 计算 HMAC，接收人用 `receive-source` 校验凭据代、消息序号和归属。旧凭据保存在私有目录以核查历史。
- 调查人员通过 `review-queue` 和 `open-case` 办理线索并冻结当前依据。来源核实通过 `submit-evidence` 登记。裁决人用 `rule-case` 对每条决定，排除需要准确引用独立、有效的核验证据。相关证据变化后可用 `refresh-case` 更新。
- 两组案件之间新发现相似关系时，调查人用 `register-link` 提交有独立来源和逐对覆盖范围的关联。覆盖内每条须标注 `shared-material`（同一批次或来源转入）、`independent`（各有独立消费凭据和不同履约事实）或 `similar-wording`（仅原文表述相近），系统按实际批次、来源记录、消费凭据和原文核验，不符即拒绝。`merge-link` 只把同一材料与表述相近的对象并入合并调查范围，`independent` 对象和两案原有独立证据、原裁决都保留。合并范围内 `link` 会给出各案有效证据、应交由哪一案处理的待核对象，以及合并时和当前的贡献差异。`split-link`、`adjust-link` 可对某条关联或某案局部证据重新分开办理；`link-check` 用现行事实复验覆盖范围，来源或证据实际不再适用时提示拆分。关联更正用 `register-link --supersedes` 另立关联，原关联转为 `corrected`，不得继续合并。`link-ruling` 可按案独立查询原裁决。相似关系本身不构成任何个别处分的资格依据。
- 消费事实更正用 `correct-delivery`，排除决定可走 `submit-appeal` 和 `decide-appeal`。事实更正没有撤销独立裁决的权限。申诉恢复采用当前可核验的消费事实。
- `score` 显示目前的实际贡献。审计员通过 `publish-score` 核对预期游标和前次摘要后出件。已发版本保留当时权重与范围，`verify-score` 需要从独立渠道取得的预期摘要。
- `shadow-policy` 查询候选规则对当前资料的影响，不入账。已安装的新规则要改变现有贡献时，先 `preview-reweight`，经调查人提出申请、审计员确认后方可落实。
- 用 `issue-notice` 形成对商家的评分变动解释，并用 `ack-notice` 确认实际收到。`case-packet`、`verify-source`、`inspect-evidence` 和 `verify-shop` 核查不同来源的实际证据。通知不包含评价或凭据正文。

审查台访问真实输入时需遵循使用方的权限与留存规则。对由独立经办提供的事实做真实性绑定和一致性核验，来件所述消费、来源判断和申诉理由须由该经办实际核实。
