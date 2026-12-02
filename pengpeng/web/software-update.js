"use strict";

// 设置页会随导航重建，下载却可以在后台继续。把任务留在控制器里：
// 设置页和弹窗始终展示同一份报价、下载进度和重启状态。
function createSoftwareUpdater(request, saveSettings, readSource) {
  const get = id => document.getElementById(id);
  const dialog = get("update-dialog");
  const routes = {mirror: "国内镜像", github: "GitHub 直连"};
  const releases = get("update-download").href;
  let phase = "idle", offer = null, status = "", notice = "", error = false;
  let done = 0, total = 0, route = "", downloadRoute = "", saving = false;

  function bytes(value) {
    if (!Number.isFinite(value) || value < 0) return "未知";
    let n = value, i = 0;
    const units = ["B", "KiB", "MiB", "GiB"];
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
    return n.toLocaleString("zh-CN", {maximumFractionDigits: 1}) + " " + units[i];
  }
  function tag(value) { return /^v/i.test(value) ? value : "v" + value; }
  function canDownload() { return ["patch", "full"].includes(offer?.kind); }
  function note(id, message) {
    const el = get(id);
    if (!el) return;
    if (el.textContent !== message) el.textContent = message;
    el.hidden = !message;
    el.classList.toggle("update-error", error);
  }
  function render() {
    const button = get("check-updates");
    const transferring = phase === "downloading", restarting = phase === "installing";
    if (button) {
      get("update-source").disabled = saving || phase === "checking" || transferring || restarting;
      get("auto-check-updates").disabled = saving;
      button.hidden = transferring || phase === "ready" || restarting;
      button.disabled = saving || phase === "checking";
      button.textContent = phase === "checking" ? "正在检查…" : offer ? "重新检查" : "检查更新";
      const review = get("update-review");
      review.hidden = !offer;
      review.textContent = restarting ? "正在重启…" : transferring ? "查看下载进度" :
        phase === "ready" ? "查看待安装更新" : "查看新版";
      review.disabled = saving || restarting;
      note("update-status", status);
    }
    if (!offer) return;
    const ready = phase === "ready";
    const manual = !canDownload();
    get("update-title").textContent = ready ? "更新已就绪" : restarting ? "正在重启砰砰解析台" :
      transferring ? "正在准备更新" : "发现新版砰砰解析台";
    const versions = tag(offer.current) + " → " + tag(offer.latest);
    get("update-description").textContent = versions + (ready ? "。重启后使用新版。" :
      manual ? "。" + (offer.message || "请前往发布页查看说明并手动更新。") :
      transferring ? "。下载期间可以继续使用解析台。" :
      offer.kind === "full" ? "。此版本需要下载完整包。" : "。只下载有变化的程序文件。");
    get("update-package").hidden = manual;
    get("update-kind").textContent = offer.kind === "full" ? "完整包" : "增量补丁";
    get("update-size").textContent = bytes(offer.size);
    get("update-route-detail").hidden = !routes[downloadRoute || route];
    get("update-route-label").textContent = downloadRoute ? "下载线路" : "查询线路";
    get("update-route-name").textContent = routes[downloadRoute || route] || "";
    const progress = get("update-progress");
    progress.hidden = !transferring;
    if (total > 0) { progress.max = total; progress.value = done; }
    else progress.removeAttribute("value");
    note("update-notice", notice);
    const link = get("update-download"), apply = get("update-apply");
    link.href = offer.url || releases;
    link.classList.toggle("primary", manual);
    link.textContent = manual ? "前往 GitHub 下载 ↗" : "GitHub 发布页 ↗";
    apply.hidden = manual;
    apply.disabled = transferring || restarting;
    apply.textContent = ready ? "重启并更新" : restarting ? "正在重启…" :
      transferring ? "准备中…" : offer.kind === "full" ? "下载完整包" : "下载补丁";
    get("update-close").textContent = transferring ? "后台继续" : restarting ? "关闭" : "稍后";
  }
  function show() {
    if (!dialog.open) dialog.showModal();
  }
  async function check(manual) {
    if (saving || phase === "checking") return;
    if (["downloading", "ready", "installing"].includes(phase)) {
      if (manual) show();
      return;
    }
    phase = "checking"; offer = null; error = false; status = "正在检查稳定版本…"; render();
    try {
      const result = await request("check_updates", {source: readSource()});
      offer = result.available ? result : null;
      phase = offer ? "offered" : "idle";
      status = result.message || (offer ? "发现新版 " + tag(offer.latest) : "已完成检查");
      notice = ""; route = result.source || ""; downloadRoute = ""; done = total = 0;
      render();
      if (offer) show();
    } catch (e) {
      phase = "idle"; error = true; status = "检查失败：" + e.message; render();
    }
  }
  async function apply() {
    if (!canDownload() || !["ready", "offered"].includes(phase)) return;
    error = false;
    // 两次授权分开：下载只准备文件，直到用户按「重启并更新」才请求安装。
    if (phase === "ready") {
      phase = "installing"; status = notice = "正在关闭当前窗口并启动新版…"; render();
      try { await request("install_update", {latest: offer.latest}); }
      catch (e) { phase = "ready"; error = true; status = notice = "未能重启：" + e.message; render(); }
      return;
    }
    phase = "downloading"; done = total = 0; downloadRoute = ""; status = notice = "正在准备下载…"; render();
    try {
      const result = await request("download_update", {latest: offer.latest, kind: offer.kind});
      // 下载前可能发现目录已变化。以新方案替换报价：完整包须重新确认；
      // 无法确认安装身份时只显示发布页，不保留旧补丁的下载或重启按钮。
      if (result.ready === false && ["full", "manual"].includes(result.kind)) {
        offer = {...offer, ...result}; phase = "offered"; route = offer.source || ""; downloadRoute = "";
        status = offer.message || (offer.kind === "full" ? "当前安装无法使用此补丁。是否改为下载完整包？" : "请从发布页手动更新。");
        notice = offer.kind === "manual" ? "" : status;
      } else if (result.ready === true) {
        if (result.source) downloadRoute = result.source;
        phase = "ready"; status = "更新已就绪，重启后使用新版。"; notice = "";
      } else throw new Error("未收到文件准备完成的确认，请重试。");
    } catch (e) {
      phase = "offered"; error = true; status = notice = "下载失败：" + e.message;
    }
    render();
  }
  function progress(event) {
    if (phase !== "downloading") return;
    done = Number(event.done) || 0; total = Number(event.total) || 0;
    if (event.source) downloadRoute = event.source;
    status = notice = [event.message || (total ? "正在下载" : "正在校验和准备文件…"), total > 0 ? bytes(done) + " / " + bytes(total) : ""]
      .filter(Boolean).join(" · ");
    render();
  }
  function mount(after, settings, version) {
    after.after(get("software-update-setting").content.cloneNode(true));
    get("update-version").textContent = version ? "当前版本 " + tag(version) : "";
    const source = get("update-source"), auto = get("auto-check-updates");
    source.value = settings.update_source || "auto"; auto.checked = settings.auto_check_updates !== false;
    async function save(key, value) {
      saving = true; render();
      try {
        const saved = await saveSettings({[key]: value});
        settings = saved;
        // 已验证的待安装更新不因切换线路失效；未下载的旧报价必须按新线路重新查询。
        if (key === "update_source" && !["ready", "installing"].includes(phase)) {
          phase = "idle"; offer = null; status = ""; error = false;
        }
      } catch (e) {
        source.value = settings.update_source || "auto"; auto.checked = settings.auto_check_updates !== false;
        status = "设置未保存：" + e.message; error = true;
      } finally { saving = false; render(); }
    }
    source.onchange = () => save("update_source", source.value);
    auto.onchange = () => save("auto_check_updates", auto.checked);
    get("check-updates").onclick = () => check(true);
    get("update-review").onclick = show;
    render();
  }
  get("update-close").onclick = () => dialog.close();
  get("update-apply").onclick = apply;
  return {mount, check, progress};
}
