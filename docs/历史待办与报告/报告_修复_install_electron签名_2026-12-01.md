# 修复报告：release 打包失败 —— `_install_electron` 签名与调用约定不匹配

## 一句话结论

`src/res_install.py` 的 `_install_electron` 是 **a683（换壳 P4）重构留下的半成品**：函数签名还是老形态
（`reader/staging/cur/say/prog/res/...`），函数体却引用了一个签名里根本没有的变量 `force`，
而调用方 `_run` 已按**新约定** `fn(staging, say, force, prog=prog)` 调用它。

后果有两层：

1. **Python 运行时**：一走到 `if not force:`（第 290 行）就 `NameError: name 'force' is not defined`。
   即 Electron 运行时「已装、检查 marker」时会炸。
2. **Cython 编译期**（release 打包必经）：`cythonize` 在编译 `res_install.py` 时**直接报错**
   `src\res_install.py:290:15: undeclared name not builtin: force`，
   导致 `_stage_src_pyd` 抛异常 → `build.py` 抛出 `[发布守卫] Cython 编译失败，禁止发布` →
   **release 安装包根本打不出来**。

debug 包不受影响（它不跑 Cython，源码明文进包），所以这个 bug 长期潜伏没暴露。

---

## 证据（实测）

### 1. release 打包日志（`打包.bat` → `src/build.py`）

stdout 末尾停在 pyd 列表，随后：
```
[失败] 后端打包未通过（上方有具体原因），未继续出包。
```
stderr 里是真正的根因：
```
[发布守卫] Cython 编译失败，禁止发布：Cython 编译失败：
[('res_install.py', "cython: on.exe")) and os.path.isfile(marker):\n        if not force:\n
   ^\n---\nsrc\\res_install.py:290:15: undeclared name not builtin: force\n")]
```

### 2. 当前代码（`src/res_install.py:276`）

```python
def _install_electron(reader, staging, cur, say, prog, res,
                       should_cancel=None, total=None):
    ...
    if os.path.isfile(os.path.join(dst, "electron.exe")) and os.path.isfile(marker):
        if not force:                       # ← 第 290 行：force 未定义
            say("· Electron 运行时已安装，跳过 ...")
            return False
        ...
    got = reader.extract_all(root, kinds=["electron"], progress=_prog,
                             should_cancel=should_cancel)   # ← 老写法：自己去解包
    ...
    res["installed"].append("electron")     # ← 老写法：自己写 res
```

### 3. 调用方（`src/res_install.py:231-243`）—— 已用新约定

```python
if fn in _PROGRESSIVE:
    ...
    ok = fn(staging, say, force, prog=prog)
else:
    ok = fn(staging, say, force)
if ok:
    res["installed"].append(k)              # ← 由调用方统一写 res
```

`_INSTALLERS` 里 electron 确实指向 `_install_electron`（第 890 行），
所以它**一定**会以新签名 `(staging, say, force, prog=prog)` 被调用。

### 4. 架构说明（新约定怎么拿数据）

- `_run` 在第 211 行**已经把资源包里的 electron zip 解到 `staging` 了**：
  `reader.extract_all(staging, kinds=rest, ...)`。
- 所以新架构下安装器**不需要自己 extract**，直接从 `staging` 目录取文件。
- 参照实现 `_make_doc_installer`（第 871 行，文档工具三项 pandoc/poppler/libreoffice 就是这么写的）：

```python
def _make_doc_installer(kind):
    def _install(staging, say, force=False, prog=None, pkg_ver=""):
        if doc_tool_installed(kind) and not force:
            if _doc_tool_skip(...):
                return False
        src = os.path.join(staging, kind)
        ...
        return _verify_doc_tool(kind, label, say)
    return _install
```

- 资源包里 electron 的形态是 **`electron/<name>.zip`**（见 `src/build.py:973`
  `{"kind": "electron", "file": "electron/" + f, ...}`），
  即 zip 会落在 `staging/electron/<name>.zip`。

---

## 建议修法（供 AI 评估，不照抄）

把 `_install_electron` 改成新签名、从 `staging` 取 zip、返回 `bool`（由调用方写 `res`），
不要再自己调 `reader.extract_all` / 写 `res` / 用 `cur`：

```python
def _install_electron(staging, say, force=False, prog=None):
    """Electron 运行时离线落位：staging/electron/*.zip → runtime_root()/electron/。"""
    import zipfile
    root = runtime_root()
    dst = os.path.join(root, "electron")
    marker = os.path.join(root, ".electron_ok")
    if os.path.isfile(os.path.join(dst, "electron.exe")) and os.path.isfile(marker):
        if not force:
            say("· Electron 运行时已安装，跳过（删 offline_runtime/.electron_ok 可重装）")
            return False
        shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(dst, exist_ok=True)
    try:
        os.remove(marker)
    except OSError:
        pass
    src = os.path.join(staging, "electron")          # 资源已由 _run 解到 staging
    zips = [os.path.join(src, f) for f in os.listdir(src)
            if f.lower().endswith(".zip")] if os.path.isdir(src) else []
    if not zips:
        raise InstallError("包内无 Electron 运行时 zip（staging/electron/ 为空）")
    say("解出 Electron 运行时 → %s …" % dst)
    zp = zips[0]
    with zipfile.ZipFile(zp) as z:
        z.extractall(dst)
    # 可保留进度回调 prog（解 zip 无细粒度进度，可省略或按文件数报）
    if not os.path.isfile(os.path.join(dst, "electron.exe")):
        raise InstallError("Electron 解包校验失败（缺 electron.exe）")
    with open(marker, "w", encoding="utf-8") as f:
        f.write("ok")
    say("✓ electron 完成（源码形态 run.bat 将直接使用该运行时）")
    return True
```

要点：
- **签名对齐** `(staging, say, force=False, prog=None)`。
- **不再用 `reader`/`cur`/`res`/`should_cancel`/`total`**——这些是新架构下由 `_run` 统管的，
  安装器只管「从 staging 搬文件 + 返回 ok」。
- 若想保留进度条体验，可把 `_install_electron` 加进 `_PROGRESSIVE`（现在是心跳兜底即可，zip 解包很慢但无细粒度进度）。
- 注意：`staging/electron/` 里到底是 zip 还是已解开的目录，取决于 `reader.extract_all` 对该 kind 的处理；
  若 `extract_all` 已经把 zip 解成目录，则改成直接搬运目录、去掉 zipfile 逻辑。**以实测 staging 落盘形态为准**（建议修复后跑一次资源包安装验证）。

---

## 验收标准

1. **`python -c "import ast; ast.parse(open('src/res_install.py',encoding='utf-8').read())"`** 通过（语法）。
2. **Cython 编译**：`python -m compileall` 不够，必须让 `tools/cythonize_build.build_all(force=True)` 编过
   （或直接 `python src/build.py` 走一遍到 `[发布守卫] src pyd 校验通过（N 个）`）。
3. **打包**：`打包.bat` 跑完 **EXIT=0**，`dist/electron_setup/前端控制台-Setup-*.exe` 生成。
4. **功能**：资源包安装 electron 这一项能正常解包落位、写 `.electron_ok`；重装（force）行为正确。
5. 不要改 `_INSTALLERS`/`_PROGRESSIVE` 的映射（除非要把 electron 纳入 progressive）。

---

## 附：不要动的东西

- 本 bug **不是** `build.py` / spec / builder 配置的问题，别去改 Cython exclude 绕过
  （那会让 `res_install.py` 成为包里唯一明文可反编译模块，虽然可接受但不是根治）。
- 其他安装器（`_install_node/_install_git/_install_claude/_install_codegraph/_install_onlyoffice/_install_pydeps/_make_doc_installer`）
  签名都已经是对的（`(staging, say, force=False, prog=None)`），**只有 `_install_electron` 是异类**，只改它一个。
