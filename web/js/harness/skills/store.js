// 技能仓库面板自己的界面状态仓库：组件订阅它重画，skills.js 的各条异步链往里落数据。
// 受管字段只放标量或「改内容就整个换掉」的数组 / 对象（skills.js 里留了真身、快照经
// skRenderHome / skRenderDetail 换引用进来），就地改了仓库判它没变、组件不重画。
import { createStore } from '../../core/store.js';

export const SK_UI = createStore({
  view: 'home',        // 当前视图：'home' 发现/已安装 | 'detail' 技能详情
  tab: 'top',          // 发现页榜单标签（model.js 的 SK_TABS id）
  topic: '全部',        // 话题筛选（model.js 的 SK_TOPICS 之一；'全部' 不过滤）
  rows: null,          // 榜单快照（skills.js 的 SK.rows 真身的数组快照）；null = 一张榜都还没拉到过
  loading: false,      // 榜单在途：网格写「加载中…」
  inst: [],            // 已安装列表快照
  sel: [],             // 勾选待导出的技能名数组（导出离线包用）
  updates: {},         // 检查更新的结论快照：技能名 → 有没有更新（true/false）
  status: null,        // 顶栏状态条：{ dot: 'ok'|'mid'|'bad', text }；null = 还没拉到
  srcOpts: [],         // 技能下载源下拉的选项（{ id, name }）；空 = 还没拉到，下拉写「源…」
  srcMode: '',         // 当前生效的下载源 id
  det: null,           // 详情快照（skills.js 的 SK.det 真身被翻译链就地补 body_zh，浅快照进来）；null = 在途或不在详情页
  detWait: null,       // 详情在途时的占位文案（远程「加载详情…」/ 本地「读取本地技能…」）
  detErr: null,        // 详情拉取 / 读取失败的占位文案；null = 没有失败
  detZh: false,        // 详情正文是否显示中文译文
  zhBusy: false,       // 「翻译正文」在途：按钮变「翻译中…」并禁用
  instKeys: [],        // 正在安装的技能 key（可以同时装好几个，各管各的按钮）：对应的按钮变「安装中…」并禁用
  pack: null,          // 离线包导入预览：{ token, skills }；null = 模态关着
  packBusy: false,     // 「安装所选」在途：按钮禁用、模态还开着，回来才整个关掉
  homeAt: null,        // 回到首页那一刻的 { top }（列表挂出来之后把滚动位置恢复到那儿）；每次回首页换新对象
});
