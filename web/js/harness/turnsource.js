// harness turnsource.js：回合头的来源——这一回合是谁开的。
//
// 名单与后端开回合时用的词表是同一份（v4feed.TURN_ORIGINS），增减两边一起改
// （tests/test_v4feed.py 对拍）。这里只放名字、文案与图标名，不带渲染：现有的
// 渲染和并存的渲染层都从这里取。
//
//   userInput         用户自己开口的回合：没有来源行，它的边界就是那条用户消息
//   team_notice       Agent Teams 的团队通知叫醒了这个会话（成员的完成 / 汇报）
//   backgroundResult  CLI 自发：后台任务完成通知、协作回传续跑
//   renew             上下文超窗后的自动续接
export const TURN_SOURCE_TEXT = {
  team_notice: '成员回报叫醒了这一回合',
  backgroundResult: '后台任务完成叫醒了这一回合',
  renew: '上下文超窗，自动续接',
};
export const TURN_SOURCE_ICON = {
  team_notice: 'users',
  backgroundResult: 'zap',
  renew: 'refresh',
};

/** 被叫醒的回合：不是用户开口开的，没有用户气泡，边界由回合头给出。 */
export function isWokenTurn(origin) {
  return !!origin && origin !== 'userInput';
}

/** 来源行的文案。后端新加、这里还没跟上的来源按通用说法。 */
export function turnSourceText(origin) {
  return TURN_SOURCE_TEXT[origin] || '系统唤起了这一回合';
}

/** 来源行的图标名（ICO16 的键）。 */
export function turnSourceIcon(origin) {
  return TURN_SOURCE_ICON[origin] || 'robot';
}
