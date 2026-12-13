// 会话流组件里直接 import 的裸名（react、react-dom/client、@tanstack/react-virtual）指到 vendor 下的哪个文件。
//
// 工程自己的模块不写 vendor 的相对路径，写裸名；解析它的人共用这一份表：页面的 importmap（web/index.html，
// 守卫比对两边必须一致）、测试的模块加载器（tests/js/helpers/load-web.mjs）、模块分析器、vendor 的生成脚本。
// 路径是页面根相对、不带版本参数——vendor 文件改名或换版本时只改这里。

export const BARE = Object.freeze({
  'react': '/vendor/react/react.js',
  'react/jsx-runtime': '/vendor/react/jsx-runtime.js',
  'react-dom': '/vendor/react-dom/index.js',
  'react-dom/client': '/vendor/react-dom/client.js',
  'react-dom/server': '/vendor/react-dom/server.js',
  '@tanstack/react-virtual': '/vendor/tanstack-virtual/react-virtual.js',
});

/** 这个名字是不是登记过的裸名。 */
export function isBare(name) {
  return Object.prototype.hasOwnProperty.call(BARE, name);
}

/** 登记过的裸名对应的文件路径（root 是工程根；没登记的返回 undefined）。 */
export function bareFile(name, root) {
  return Object.prototype.hasOwnProperty.call(BARE, name) ? root + BARE[name] : undefined;
}
