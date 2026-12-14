# esbuild（进仓库的那一份）

JSX 转译（`tools/web-build/build.mjs`）与 vendor 生成（`tools/web-build/vendor.mjs`）用的转译器。放进仓库是为了拉下代码就能转译：
不靠 `tools/js-tooling/node_modules`（那是 `npm install` 装出来的、不入库）。

- 只带 Windows 64 位（`win32-x64`）；别的平台照旧用 npm 装的那份。取法在 `tools/web-build/esbuild.mjs`。
- 这里的文件都是 npm 包里的原样文件：`package.json`、`LICENSE.md`、`lib/main.js` 来自 `esbuild@0.28.2`，
  `esbuild.exe` 来自 `@esbuild/win32-x64@0.28.2`。别手改；包名、版本、每个文件的校验值登记在 `tools/web-build/vendor-spec.mjs`
  （`ESBUILD`）。
- 重新生成或核对：`node tools/web-build/esbuild-vendor.mjs`（从 npmmirror 下载、核对 npm 登记的校验值、写出、回填登记）；
  加 `--check` 只比对。要联网。
- 平时的守卫（`tests/test_web_build.py`）只查这里的文件与登记一致，不联网。

esbuild 是 Evan Wallace 的作品，MIT 许可，见 `LICENSE.md`。
