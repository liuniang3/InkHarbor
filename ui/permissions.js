export const accessOptions = {
  read: ["只读", "墨港附加档：不开放修改或执行工具。"],
  manual: ["手动审批", "遵循 CLI 许可规则。只有 CLI 需要你确认的操作才弹窗。"],
  acceptEdits: ["自动接受编辑", "由 CLI 自动放行符合规则的文件编辑；其他操作仍可能询问。"],
  plan: ["计划模式", "用原生计划权限分析任务；准备执行时由你另选档位。"],
  auto: ["自动审批", "由 Claude Code 的自动审批机制判断，能否使用取决于 CLI、模型和策略。"],
  dontAsk: ["不询问", "CLI 拒绝原本需要询问的操作；已允许的操作仍可执行，不是只读。"],
  bypassPermissions: ["完全访问", "跳过一般 CLI 工具授权；仅在你确认后启用。"],
};

const alias = { default: "manual", full: "bypassPermissions" };
export const accessName = mode => accessOptions[alias[mode] || mode]?.[0] || mode;
