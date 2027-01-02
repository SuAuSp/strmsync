(() => {
  const RUN_STATUS_LABELS = {
    running: "扫描中",
    dry_run: "演练预览",
    succeeded: "成功",
    failed: "失败",
    conflict: "存在冲突",
  };
  const RUN_STATUS_TONES = {
    running: "active",
    dry_run: "paused",
    succeeded: "running",
    failed: "danger",
    conflict: "warning",
  };

  function formatCompactLocalTime(date, now) {
    const pad = (value) => String(value).padStart(2, "0");
    const diffSeconds = Math.round((date.getTime() - now.getTime()) / 1000);
    const absSeconds = Math.abs(diffSeconds);
    if (absSeconds < 60) {
      return diffSeconds >= 0 ? "即将运行" : "刚刚";
    }
    if (absSeconds < 3600) {
      const minutes = Math.max(1, Math.round(absSeconds / 60));
      return diffSeconds >= 0 ? `${minutes} 分钟后` : `${minutes} 分钟前`;
    }
    const hm = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
    const sameDay =
      date.getFullYear() === now.getFullYear() &&
      date.getMonth() === now.getMonth() &&
      date.getDate() === now.getDate();
    if (sameDay) return `今天 ${hm}`;
    if (date.getFullYear() === now.getFullYear()) {
      return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${hm}`;
    }
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${hm}`;
  }

  function formatLocalTimes(root = document) {
    const now = new Date();
    root.querySelectorAll("time[data-localtime]").forEach((element) => {
      const iso = element.getAttribute("datetime");
      if (!iso) return;
      const date = new Date(iso);
      if (Number.isNaN(date.getTime())) return;
      const pad = (value) => String(value).padStart(2, "0");
      const local = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
        `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
      element.title = local;
      element.textContent = element.hasAttribute("data-compact-time")
        ? formatCompactLocalTime(date, now)
        : local;
    });
  }
  formatLocalTimes();
  setInterval(() => {
    if (document.visibilityState !== "hidden" && document.querySelector("time[data-compact-time]")) {
      formatLocalTimes();
    }
  }, 30000);

  const progressBar = document.querySelector("#pjax-progress");
  const toastStack = document.querySelector("#toast-stack");
  let progressDelayTimer = null;
  let progressHideTimer = null;

  function startProgress() {
    if (!progressBar) return;
    clearTimeout(progressDelayTimer);
    clearTimeout(progressHideTimer);
    progressDelayTimer = setTimeout(() => {
      progressBar.classList.remove("finishing");
      progressBar.classList.add("loading");
    }, 120);
  }

  function finishProgress() {
    if (!progressBar) return;
    clearTimeout(progressDelayTimer);
    if (!progressBar.classList.contains("loading")) return;
    progressBar.classList.remove("loading");
    progressBar.classList.add("finishing");
    progressHideTimer = setTimeout(() => {
      progressBar.classList.remove("finishing");
    }, 280);
  }

  function showToast(message, tone = "info") {
    if (!message || !toastStack) return;
    const toast = document.createElement("div");
    toast.className = `toast toast-${tone}`;
    toast.setAttribute("role", "status");
    const text = document.createElement("span");
    text.textContent = message;
    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "toast-close";
    closeBtn.setAttribute("aria-label", "关闭提示");
    closeBtn.textContent = "×";
    const dismiss = () => {
      if (toast.classList.contains("leaving")) return;
      toast.classList.add("leaving");
      setTimeout(() => toast.remove(), 180);
    };
    closeBtn.addEventListener("click", dismiss);
    toast.append(text, closeBtn);
    toastStack.append(toast);
    while (toastStack.children.length > 3) {
      toastStack.firstElementChild?.remove();
    }
    setTimeout(dismiss, 3200);
  }

  function extractNotice(doc) {
    const noticeEl = doc.querySelector("[data-notice]");
    if (!noticeEl) return null;
    const text = noticeEl.querySelector("span")?.textContent?.trim() || "";
    const tone = noticeEl.classList.contains("notice-success")
      ? "success"
      : (noticeEl.classList.contains("notice-danger") ? "danger" : "info");
    return text ? { text, tone } : null;
  }

  const TASK_SORT_FIELDS = new Set(["updated", "created", "scanned", "name"]);
  const TASK_NAME_COLLATOR = new Intl.Collator("zh-CN", { numeric: true, sensitivity: "base" });

  function defaultSortDir(sortBy) {
    return sortBy === "name" ? "asc" : "desc";
  }

  function loadTaskSortPreference() {
    let priorityFirst = true;
    let sortBy = "updated";
    let sortDir = defaultSortDir(sortBy);
    try {
      const savedPriority = localStorage.getItem("strmsync-sort-priority");
      if (savedPriority === "0" || savedPriority === "false") {
        priorityFirst = false;
      } else if (savedPriority === "1" || savedPriority === "true") {
        priorityFirst = true;
      }
      const savedBy = localStorage.getItem("strmsync-sort-by");
      if (savedBy && TASK_SORT_FIELDS.has(savedBy)) {
        sortBy = savedBy;
        sortDir = defaultSortDir(sortBy);
        const savedDir = localStorage.getItem("strmsync-sort-dir");
        if (savedDir === "asc" || savedDir === "desc") {
          sortDir = savedDir;
        }
      }
    } catch {}
    return { priorityFirst, sortBy, sortDir };
  }

  function saveTaskSortPreference(priorityFirst, sortBy, sortDir) {
    try {
      localStorage.setItem("strmsync-sort-priority", priorityFirst ? "1" : "0");
      localStorage.setItem("strmsync-sort-by", sortBy);
      localStorage.setItem("strmsync-sort-dir", sortDir);
    } catch {}
  }

  function parseTimestamp(iso) {
    if (!iso) return Number.NaN;
    const value = Date.parse(iso);
    return Number.isNaN(value) ? Number.NaN : value;
  }

  function compareTaskItems(a, b, { priorityFirst, sortBy, sortDir }) {
    const mult = sortDir === "asc" ? 1 : -1;
    const compareNames = () => TASK_NAME_COLLATOR.compare(a.dataset.name || "", b.dataset.name || "");
    const compareIds = () => Number(a.dataset.taskId || 0) - Number(b.dataset.taskId || 0);
    const compareTimestamps = (key, missingLast) => {
      const ta = parseTimestamp(a.dataset[key] || "");
      const tb = parseTimestamp(b.dataset[key] || "");
      const aMissing = Number.isNaN(ta);
      const bMissing = Number.isNaN(tb);
      if (aMissing && bMissing) return 0;
      if (missingLast) {
        if (aMissing) return 1;
        if (bMissing) return -1;
      } else {
        if (aMissing) return 1 * mult;
        if (bMissing) return -1 * mult;
      }
      return ta === tb ? 0 : (ta < tb ? -1 : 1) * mult;
    };

    if (priorityFirst) {
      const ra = Number(a.dataset.statusRank ?? 3);
      const rb = Number(b.dataset.statusRank ?? 3);
      if (ra !== rb) return ra - rb;
    }

    let diff = 0;
    if (sortBy === "updated") {
      diff = compareTimestamps("updated", false);
    } else if (sortBy === "created") {
      diff = compareTimestamps("created", false);
    } else if (sortBy === "scanned") {
      diff = compareTimestamps("scanned", true);
    } else if (sortBy === "name") {
      diff = compareNames() * mult;
    }

    if (diff !== 0) return diff;
    const nameDiff = compareNames();
    return nameDiff !== 0 ? nameDiff : compareIds();
  }

  function sortTaskContainer(container, itemSelector, sortSpec) {
    if (!container) return;
    const items = [...container.querySelectorAll(itemSelector)];
    if (items.length <= 1) return;
    items.sort((a, b) => compareTaskItems(a, b, sortSpec));
    container.append(...items);
  }

  function scrollSidebarToActive(smooth = false) {
    const sidebarList = document.querySelector(".sidebar-list");
    const activeSidebarTask = sidebarList?.querySelector(".sidebar-task.active");
    if (!sidebarList || !activeSidebarTask) return;
    const scrollNow = () => {
      const listRect = sidebarList.getBoundingClientRect();
      const itemRect = activeSidebarTask.getBoundingClientRect();
      if (sidebarList.scrollWidth > sidebarList.clientWidth + 1) {
        const delta = (itemRect.left - listRect.left) - (listRect.width - itemRect.width) / 2;
        const targetLeft = Math.max(0, sidebarList.scrollLeft + delta);
        if (smooth && typeof sidebarList.scrollTo === "function") {
          sidebarList.scrollTo({ left: targetLeft, behavior: "smooth" });
        } else {
          sidebarList.scrollLeft = targetLeft;
        }
      } else if (sidebarList.scrollHeight > sidebarList.clientHeight + 1) {
        const outOfView = itemRect.top < listRect.top + 8 || itemRect.bottom > listRect.bottom - 8;
        if (!outOfView) return;
        const delta = (itemRect.top - listRect.top) - (listRect.height - itemRect.height) / 2;
        const targetTop = Math.max(0, sidebarList.scrollTop + delta);
        if (smooth && typeof sidebarList.scrollTo === "function") {
          sidebarList.scrollTo({ top: targetTop, behavior: "smooth" });
        } else {
          sidebarList.scrollTop = targetTop;
        }
      }
    };
    scrollNow();
    if (!smooth) requestAnimationFrame(scrollNow);
  }

  function initSidebar(smooth = false) {
    const sidebarList = document.querySelector(".sidebar-list");
    if (sidebarList) {
      sortTaskContainer(sidebarList, ":scope > .sidebar-task", loadTaskSortPreference());
    }
    scrollSidebarToActive(smooth);
  }

  const randomKey = () => Array.from(crypto.getRandomValues(new Uint8Array(16)),
    (value) => value.toString(16).padStart(2, "0")).join("");

  function initTaskForm() {
  const taskForm = document.querySelector("#task-form");
  const versions = document.querySelector("#versions");

  if (taskForm) {
    let step = Number(taskForm.dataset.initialStep || 1);
    const panels = [...taskForm.querySelectorAll("[data-step-panel]")];
    const navigation = taskForm.querySelector(".step-actions");
    const back = navigation.querySelector("[data-step-back]");
    const next = navigation.querySelector("[data-step-next]");
    const submitActions = taskForm.querySelector(".form-actions");
    const indicators = [...document.querySelectorAll(".steps li")];
    const stepError = taskForm.querySelector("#step-error");

    const cleanupToggle = taskForm.querySelector("#cleanup-companions-toggle");
    const companionPanel = taskForm.querySelector("#companion-suffixes-panel");
    const companionInput = taskForm.querySelector("#companion-suffixes-input");
    if (cleanupToggle && companionPanel) {
      const syncCompanionPanel = () => {
        companionPanel.hidden = !cleanupToggle.checked;
        if (cleanupToggle.checked && companionInput && !companionInput.value.trim()) {
          companionInput.value = ".nfo, -thumb.jpg";
        }
      };
      syncCompanionPanel();
      cleanupToggle.addEventListener("change", syncCompanionPanel);
    }

    function updateDraftSummary() {
      const summary = document.querySelector("#draft-summary");
      if (!summary) return;
      const key = taskForm.elements.namedItem("task_key")?.value || "—";
      const src = taskForm.elements.namedItem("source_root")?.value || "—";
      const dst = taskForm.elements.namedItem("destination_root")?.value || "—";
      const firstEp = taskForm.elements.namedItem("first_episode")?.value || "1";
      const lastEp = taskForm.elements.namedItem("last_episode")?.value || "不限";
      const versionCount = taskForm.querySelectorAll(".version-group").length;
      const ruleCount = taskForm.querySelectorAll(".rule-group").length;
      const mappingCount = taskForm.querySelectorAll(".mapping-row").length;
      const overwriteExisting = Boolean(taskForm.elements.namedItem("overwrite_existing")?.checked);
      const cleanupCompanions = Boolean(taskForm.elements.namedItem("cleanup_companions")?.checked);
      const companionSuffixes = (taskForm.elements.namedItem("companion_cleanup_suffixes")?.value || "").trim();
      const rows = [
        ["任务标识", key],
        ["源目录", src],
        ["目标目录", dst],
        ["集数范围", `第 ${firstEp} 集 ～ ${lastEp === "不限" ? "不限" : `第 ${lastEp} 集`}`],
        ["版本与规则", `${versionCount} 个版本，共 ${ruleCount} 条文件规则`],
        ["路径映射", mappingCount ? `${mappingCount} 条前缀映射` : "无"],
        ["已有同名文件", overwriteExisting ? "允许覆盖更新" : "拒绝覆盖（默认）"],
        ["伴随文件清理", cleanupCompanions ? (companionSuffixes || "已启用") : "不清理（默认）"],
      ];
      summary.replaceChildren(...rows.map(([label, value]) => {
        const row = document.createElement("div");
        const dt = document.createElement("dt");
        dt.textContent = label;
        const dd = document.createElement("dd");
        dd.textContent = value;
        row.append(dt, dd);
        return row;
      }));
    }

    function invalidateReviewedPreview() {
      const token = taskForm.elements.namedItem("preview_token");
      if (!token) return;
      taskForm.action = taskForm.dataset.previewUrl;
      token.remove();
      const reviewed = panels[3].querySelector("[data-reviewed-plan]");
      if (reviewed) reviewed.hidden = true;
      const confirmation = taskForm.elements.namedItem("confirm_destination_creation");
      if (confirmation) confirmation.disabled = true;
      const refreshButton = submitActions.querySelector("button[formaction]");
      if (refreshButton) refreshButton.remove();
      const primaryButton = submitActions.querySelector("button.primary-action") || submitActions.querySelector("button");
      if (primaryButton) primaryButton.textContent = "生成 dry-run 预览";
    }

    function showStep() {
      panels.forEach((panel) => { panel.hidden = Number(panel.dataset.stepPanel) !== step; });
      indicators.forEach((item, index) => {
        const number = index + 1;
        const active = number === step;
        const completed = number < step;
        item.classList.toggle("current", active);
        item.classList.toggle("completed", completed);
        item.classList.toggle("reachable", !active);
        item.setAttribute("role", "button");
        item.tabIndex = 0;
        if (active) item.setAttribute("aria-current", "step");
        else item.removeAttribute("aria-current");
      });
      back.hidden = step === 1;
      next.hidden = step >= 4;
      submitActions.hidden = step !== 4;
      navigation.hidden = false;
      if (step === 4) updateDraftSummary();
    }

    function jumpToStep(targetStep) {
      if (targetStep === step || targetStep < 1 || targetStep > panels.length) return;
      if (step === 4 && targetStep < 4) invalidateReviewedPreview();
      stepError.textContent = "";
      step = targetStep;
      showStep();
      panels[step - 1].querySelector("h2").focus();
    }

    async function advanceStep() {
      const panel = panels.find((item) => Number(item.dataset.stepPanel) === step);
      const invalid = panel.querySelector(":invalid");
      if (invalid) {
        invalid.closest("details")?.setAttribute("open", "");
        invalid.reportValidity();
        return false;
      }
      next.disabled = back.disabled = true;
      stepError.textContent = "";
      try {
        const response = await fetch("/tasks/validate-step/" + step, {
          method: "POST", body: new FormData(taskForm),
        });
        const { errors } = await response.json();
        if (!response.ok) {
          stepError.textContent = (errors || ["无法验证表单，请重试。"]).join(" ");
          return false;
        }
        step += 1;
        showStep();
        panels[step - 1].querySelector("h2").focus();
        return true;
      } catch {
        stepError.textContent = "网络连接失败。表单内容已保留，请重试。";
        return false;
      } finally {
        next.disabled = back.disabled = false;
      }
    }

    next.addEventListener("click", () => { advanceStep(); });
    back.addEventListener("click", () => {
      if (step === 4) invalidateReviewedPreview();
      stepError.textContent = "";
      step -= 1;
      showStep();
      panels[step - 1].querySelector("h2").focus();
    });
    indicators.forEach((item, index) => {
      const targetStep = index + 1;
      item.addEventListener("click", () => jumpToStep(targetStep));
      item.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          jumpToStep(targetStep);
        }
      });
    });
    taskForm.addEventListener("invalid", (event) => {
      const invalidPanel = event.target?.closest?.("[data-step-panel]");
      if (invalidPanel && invalidPanel.hidden) {
        step = Number(invalidPanel.dataset.stepPanel);
        showStep();
      }
      event.target?.closest?.("details")?.setAttribute("open", "");
    }, true);
    taskForm.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || step >= 4) return;
      if (event.target?.closest(".rule-tester") || event.target?.closest(".ai-assist-box")) return;
      const tag = event.target?.tagName;
      if (tag === "INPUT" || tag === "SELECT") {
        event.preventDefault();
        next.click();
      }
    });
    taskForm.addEventListener("submit", () => panels.forEach((panel) => { panel.hidden = false; }));
    navigation.hidden = false;
    showStep();
  }

  const RULE_PRESETS = {
    mp4: { pattern: "\\D*(\\d+).*\\.mp4$", output: "strm", suffix: ".strm" },
    mkv: { pattern: "\\D*(\\d+).*\\.mkv$", output: "strm", suffix: ".strm" },
    ass: { pattern: "\\D*(\\d+).*\\.ass$", output: "copy", suffix: ".ass" },
    srt: { pattern: "\\D*(\\d+).*\\.srt$", output: "copy", suffix: ".srt" },
  };

  function ruleMarkup(presetKey = "mp4") {
    const preset = RULE_PRESETS[presetKey] || RULE_PRESETS.mp4;
    const strmSelected = preset.output === "strm" ? " selected" : "";
    const copySelected = preset.output === "copy" ? " selected" : "";
    return `<div class="rule-group">
      <div class="rule-heading"><strong>规则 <span data-rule-number></span></strong><button type="button" class="ghost-danger" data-remove-rule>删除</button></div>
      <input type="hidden" data-field="rule_key" value="${randomKey()}">
      <div class="rule-grid">
        <label class="rule-pattern-field">源文件正则<span class="pattern-input-row"><input data-field="rule_pattern" required value="${preset.pattern}" placeholder="例如 Show-(\\d+)\\.mp4$"></span></label>
        <label>输出方式<select data-field="rule_output"><option value="strm"${strmSelected}>STRM</option><option value="copy"${copySelected}>复制</option></select></label>
        <label>目标后缀<input data-field="rule_suffix" required value="${preset.suffix}" placeholder=".strm / .ass"></label>
        <label>集数偏移<input data-field="rule_offset" type="number" value="0"></label>
      </div>
    </div>`;
  }

  function versionMarkup() {
    return `<section class="version-group">
      <div class="version-title">
        <span class="version-badge">版本 <span data-version-number></span></span>
        <span class="version-rule-count" data-version-rule-count>1 条规则</span>
      </div>
      <button class="remove-button ghost-danger" type="button" data-remove-version>删除版本</button>
      <input type="hidden" data-field="version_key" value="${randomKey()}">
      <div class="version-shared">
        <label class="template-field">共享目标模板<input data-field="version_template" required value="S01E%02d" placeholder="例如 S01E%02d"></label>
        <label class="priority-field">共享优先级<input data-field="version_priority" type="number" value="100"></label>
        <div class="template-preview" aria-live="polite"><span>生成示例</span><code data-template-preview>第 1 集 → S01E01.strm</code></div>
      </div>
      <div class="rules-list" data-rules>${ruleMarkup()}</div>
      <div class="version-footer">
        <button type="button" class="compact-button" data-add-rule>＋ 添加文件规则</button>
        <div class="quick-add-presets" data-quick-presets>
          <span class="muted">快速新增：</span>
          <button type="button" class="chip-button" data-preset="mp4">MP4</button>
          <button type="button" class="chip-button" data-preset="mkv">MKV</button>
          <button type="button" class="chip-button" data-preset="ass">ASS 字幕</button>
          <button type="button" class="chip-button" data-preset="srt">SRT 字幕</button>
        </div>
      </div>
    </section>`;
  }

  function formatTemplateExample(template, episode) {
    if (!template) return "—";
    try {
      let replaced = false;
      const rendered = template.replace(/%0?(\d*)d/, (_, width) => {
        replaced = true;
        return width ? String(episode).padStart(Number(width), "0") : String(episode);
      });
      return replaced ? rendered : template;
    } catch {
      return template;
    }
  }

  function updateVersionPreview(version) {
    const preview = version.querySelector("[data-template-preview]");
    if (!preview) return;
    const template = version.querySelector('[data-field="version_template"]')?.value?.trim() || "";
    const firstRule = version.querySelector(".rule-group");
    const suffix = firstRule?.querySelector('[data-field="rule_suffix"]')?.value?.trim() || ".strm";
    const offset = Number(firstRule?.querySelector('[data-field="rule_offset"]')?.value || 0);
    const firstEp = Number(taskForm?.elements.namedItem("first_episode")?.value || 1);
    const rendered = formatTemplateExample(template, firstEp + offset);
    preview.textContent = `第 ${firstEp + offset} 集 → ${rendered}${suffix}`;
  }

  function renumber() {
    if (!versions) return;
    const allVersions = versions.querySelectorAll(".version-group");
    allVersions.forEach((version, versionIndex) => {
      version.querySelector("[data-version-number]").textContent = String(versionIndex + 1);
      version.querySelectorAll('[data-field^="version_"]').forEach((field) => {
        field.name = `${field.dataset.field}_${versionIndex}`;
      });
      const rules = version.querySelectorAll(".rule-group");
      const countLabel = version.querySelector("[data-version-rule-count]");
      if (countLabel) countLabel.textContent = `${rules.length} 条规则`;
      rules.forEach((rule, ruleIndex) => {
        enhanceRule(rule, ruleIndex);
        addMoveControls(rule, rule.querySelector(".rule-heading"), null, rules.length <= 1);
        rule.querySelector("[data-rule-number]").textContent = String(ruleIndex + 1);
        rule.querySelectorAll("[data-field]").forEach((field) => {
          field.name = `${field.dataset.field}_${versionIndex}_${ruleIndex}`;
        });
      });
      const removeVersion = version.querySelector("[data-remove-version]");
      addMoveControls(version, removeVersion.parentElement, removeVersion, allVersions.length <= 1);
      removeVersion.disabled = allVersions.length === 1;
      version.querySelectorAll("[data-remove-rule]").forEach((button) => {
        button.disabled = rules.length === 1;
      });
      updateVersionPreview(version);
    });
  }

  function enhanceRule(rule, index) {
    if (!rule.querySelector("details.rule-editor")) {
      const editor = document.createElement("details");
      editor.className = "rule-editor";
      editor.open = index === 0;
      const summary = document.createElement("summary");
      summary.className = "rule-summary";
      const grid = rule.querySelector(".rule-grid");
      editor.append(summary, grid);
      rule.append(editor);

      const patternRow = grid.querySelector(".pattern-input-row");
      const testerToggle = document.createElement("button");
      testerToggle.type = "button";
      testerToggle.className = "compact-button tester-inline-btn";
      testerToggle.textContent = "测试";
      testerToggle.setAttribute("aria-expanded", "false");
      if (patternRow) patternRow.append(testerToggle);

      const tester = document.createElement("div");
      tester.className = "rule-tester";
      const testerBody = document.createElement("div");
      testerBody.className = "tester-body";
      testerBody.hidden = true;
      const testerRow = document.createElement("div");
      testerRow.className = "tester-row";
      const sampleInput = document.createElement("input");
      sampleInput.type = "text";
      sampleInput.placeholder = "输入示例文件名，例如 [Nekomoe kissaten][Show][11][1080p].mp4";
      const testButton = document.createElement("button");
      testButton.type = "button";
      testButton.textContent = "测试匹配";
      const testOutput = document.createElement("span");
      testOutput.className = "tester-result";
      testOutput.setAttribute("role", "status");
      testerToggle.addEventListener("click", () => {
        const opening = testerBody.hidden;
        testerBody.hidden = !opening;
        testerToggle.setAttribute("aria-expanded", String(opening));
        testerToggle.classList.toggle("active", opening);
        if (opening) sampleInput.focus();
      });
      async function runRuleTest() {
        const filename = sampleInput.value.trim();
        if (!filename) {
          testOutput.dataset.tone = "invalid";
          testOutput.textContent = "请输入示例文件名。";
          return;
        }
        const pattern = rule.querySelector('[data-field="rule_pattern"]').value;
        const offset = Number(rule.querySelector('[data-field="rule_offset"]').value || 0);
        testButton.disabled = true;
        try {
          const response = await fetch("/api/rules/test", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ pattern, filename, episode_offset: offset }),
          });
          const data = await response.json();
          if (!response.ok) {
            testOutput.dataset.tone = "invalid";
            testOutput.textContent = data.message || "测试请求失败。";
          } else if (data.error) {
            testOutput.dataset.tone = "invalid";
            testOutput.textContent = data.error;
          } else if (data.matched) {
            testOutput.dataset.tone = "existing";
            testOutput.textContent = `匹配成功 · 提取到第 ${data.episode} 集`;
          } else {
            testOutput.dataset.tone = "creatable";
            testOutput.textContent = "未匹配该文件名";
          }
        } catch {
          testOutput.dataset.tone = "invalid";
          testOutput.textContent = "网络错误，请稍后重试。";
        } finally {
          testButton.disabled = false;
        }
      }
      testButton.addEventListener("click", runRuleTest);
      sampleInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          runRuleTest();
        }
      });
      testerRow.append(sampleInput, testButton);
      testerBody.append(testerRow, testOutput);
      tester.append(testerBody);
      grid.querySelector(".rule-pattern-field")?.append(tester);
      rule.addEventListener("input", () => {
        updateRuleSummary(rule);
        const parentVersion = rule.closest(".version-group");
        if (parentVersion) updateVersionPreview(parentVersion);
      });
      rule.addEventListener("change", () => {
        updateRuleSummary(rule);
        const parentVersion = rule.closest(".version-group");
        if (parentVersion) updateVersionPreview(parentVersion);
      });
    }
    updateRuleSummary(rule);
  }

  function updateRuleSummary(rule) {
    const pattern = rule.querySelector('[data-field="rule_pattern"]')?.value || "未填写正则";
    const outputEl = rule.querySelector('[data-field="rule_output"]');
    const outputKind = outputEl?.value || "strm";
    const outputText = outputEl?.selectedOptions[0]?.textContent || "STRM";
    const suffix = rule.querySelector('[data-field="rule_suffix"]')?.value || "无后缀";
    const offset = Number(rule.querySelector('[data-field="rule_offset"]')?.value || 0);
    const summary = rule.querySelector(".rule-summary");
    summary.replaceChildren();
    const tag = document.createElement("span");
    tag.className = `rule-kind-badge kind-${outputKind}`;
    tag.textContent = outputText;
    const code = document.createElement("code");
    code.className = "summary-pattern";
    code.textContent = pattern;
    const suffixEl = document.createElement("span");
    suffixEl.className = "summary-meta";
    suffixEl.textContent = `→ ${suffix}${offset ? `（偏移 ${offset > 0 ? `+${offset}` : offset}）` : ""}`;
    summary.append(tag, code, suffixEl);
  }

  function addMoveControls(group, container, before = null, hide = false) {
    let controls = container.querySelector(":scope > .move-controls");
    if (!controls) {
      controls = document.createElement("span");
      controls.className = "move-controls";
      for (const [direction, label] of [["up", "上移"], ["down", "下移"]]) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.dataset.move = direction;
        controls.append(button);
      }
      container.insertBefore(controls, before);
    }
    controls.hidden = hide;
    controls.firstElementChild.disabled = !group.previousElementSibling;
    controls.lastElementChild.disabled = !group.nextElementSibling;
  }

  if (versions) {
    versions.querySelectorAll("input, select").forEach((field) => {
      const match = field.name.match(/^(version_key|version_template|version_priority)_\d+$/) ||
        field.name.match(/^(rule_key|rule_pattern|rule_output|rule_suffix|rule_offset)_\d+_\d+$/);
      if (match) field.dataset.field = match[1];
    });
    document.querySelector("[data-add-version]").addEventListener("click", () => {
      versions.insertAdjacentHTML("beforeend", versionMarkup());
      renumber();
    });
    versions.addEventListener("input", (event) => {
      const version = event.target.closest(".version-group");
      if (version) updateVersionPreview(version);
    });
    versions.addEventListener("click", (event) => {
      const button = event.target.closest("button");
      if (!button) return;
      if (button.matches("[data-move]")) {
        const group = button.closest(".rule-group, .version-group");
        if (button.dataset.move === "up") group.previousElementSibling.before(group);
        else group.nextElementSibling.after(group);
        renumber();
        const editor = group.querySelector("details.rule-editor");
        if (editor) editor.open = true;
        group.querySelector("input:not([type=hidden])").focus();
        return;
      } else if (button.matches("[data-add-rule]")) {
        const list = button.closest(".version-group").querySelector("[data-rules]");
        list.insertAdjacentHTML("beforeend", ruleMarkup());
        renumber();
        const added = list.lastElementChild;
        const editor = added?.querySelector("details.rule-editor");
        if (editor) editor.open = true;
        added?.querySelector('[data-field="rule_pattern"]')?.focus();
        return;
      } else if (button.matches("[data-preset]")) {
        const list = button.closest(".version-group").querySelector("[data-rules]");
        list.insertAdjacentHTML("beforeend", ruleMarkup(button.dataset.preset));
        renumber();
        const added = list.lastElementChild;
        const editor = added?.querySelector("details.rule-editor");
        if (editor) editor.open = true;
        added?.querySelector('[data-field="rule_pattern"]')?.focus();
        return;
      } else if (button.matches("[data-remove-rule]")) {
        button.closest(".rule-group").remove();
      } else if (button.matches("[data-remove-version]")) {
        button.closest(".version-group").remove();
      } else return;
      renumber();
    });
    taskForm.addEventListener("submit", renumber);
    renumber();
  }

  const mappings = document.querySelector("#mappings");
  const renumberMappings = () => mappings?.querySelectorAll(".mapping-row").forEach((row, index) => {
    row.querySelector("input[name^='mapping_source']").name = `mapping_source_${index}`;
    row.querySelector("input[name^='mapping_media']").name = `mapping_media_${index}`;
  });
  if (mappings) {
    document.querySelector("[data-add-mapping]").addEventListener("click", () => {
      mappings.insertAdjacentHTML("beforeend", `<div class="mapping-row"><label>服务器源前缀<input name="mapping_source"></label><label>媒体服务器前缀<input name="mapping_media"></label><button type="button" data-remove-mapping>删除</button></div>`);
      renumberMappings();
    });
    mappings.addEventListener("click", (event) => {
      const button = event.target.closest("[data-remove-mapping]");
      if (button) { button.closest(".mapping-row").remove(); renumberMappings(); }
    });
    taskForm.addEventListener("submit", renumberMappings);
    renumberMappings();
  }

  const aiAssistBox = document.querySelector("#ai-assist-box");
  if (aiAssistBox && taskForm) {
    const aiDialog = document.querySelector("#ai-assist-dialog");
    const aiDialogOpenBtn = document.querySelector("#ai-dialog-open");
    const aiApplyDoneBtn = document.querySelector("#ai-apply-done");
    const aiSourcePreview = document.querySelector("#ai-source-preview");
    const aiFillBtn = document.querySelector("#ai-fill-btn");
    const aiHintInput = document.querySelector("#ai-user-hint");
    const aiStatus = document.querySelector("#ai-assist-status");
    const aiResult = document.querySelector("#ai-assist-result");
    const sourceInput = document.querySelector("#source-root");
    const destInput = document.querySelector("#destination-root");

    function syncAISourcePreview() {
      if (aiSourcePreview && sourceInput) {
        aiSourcePreview.value = sourceInput.value || "";
      }
    }
    sourceInput?.addEventListener("change", syncAISourcePreview);
    sourceInput?.addEventListener("input", syncAISourcePreview);

    if (aiDialog && aiDialogOpenBtn) {
      aiDialogOpenBtn.addEventListener("click", () => {
        syncAISourcePreview();
        aiDialog.showModal();
      });
      aiDialog.querySelectorAll("[data-ai-dialog-close]").forEach((btn) => {
        btn.addEventListener("click", () => aiDialog.close());
      });
      aiDialog.addEventListener("click", (event) => {
        if (event.target === aiDialog) aiDialog.close();
      });
    }

    function setAIStatus(text, tone = "") {
      if (!aiStatus) return;
      aiStatus.hidden = !text;
      aiStatus.textContent = text;
      if (tone) aiStatus.dataset.tone = tone;
      else delete aiStatus.dataset.tone;
    }

    function applyAIDraftToForm(draft) {
      const taskKeyInput = taskForm.elements.namedItem("task_key");
      if (taskKeyInput && !taskKeyInput.readOnly && draft.task_key) {
        taskKeyInput.value = draft.task_key;
      }
      const firstEp = taskForm.elements.namedItem("first_episode");
      if (firstEp && draft.first_episode !== undefined) {
        firstEp.value = String(draft.first_episode);
      }
      const lastEp = taskForm.elements.namedItem("last_episode");
      if (lastEp) {
        lastEp.value = draft.last_episode !== null && draft.last_episode !== undefined
          ? String(draft.last_episode)
          : "";
      }
      if (destInput && !destInput.readOnly && draft.destination_root) {
        destInput.value = draft.destination_root;
        destInput.dispatchEvent(new Event("change", { bubbles: true }));
      }
      const createDestBox = taskForm.elements.namedItem("create_destination_if_missing");
      if (createDestBox) createDestBox.checked = Boolean(draft.create_destination_if_missing);
      const overwriteBox = taskForm.elements.namedItem("overwrite_existing");
      if (overwriteBox) overwriteBox.checked = Boolean(draft.overwrite_existing);

      const cleanupToggle = document.querySelector("#cleanup-companions-toggle");
      const companionInput = document.querySelector("#companion-suffixes-input");
      if (cleanupToggle && companionInput) {
        const hasCompanions = Array.isArray(draft.companion_cleanup_suffixes) &&
          draft.companion_cleanup_suffixes.length > 0;
        cleanupToggle.checked = hasCompanions;
        if (hasCompanions) {
          companionInput.value = draft.companion_cleanup_suffixes.join(", ");
        }
        cleanupToggle.dispatchEvent(new Event("change", { bubbles: true }));
      }

      if (versions && Array.isArray(draft.versions) && draft.versions.length) {
        versions.replaceChildren();
        draft.versions.forEach((v) => {
          versions.insertAdjacentHTML("beforeend", versionMarkup());
          const group = versions.lastElementChild;
          const templateEl = group.querySelector('[data-field="version_template"]');
          const priorityEl = group.querySelector('[data-field="version_priority"]');
          if (templateEl) templateEl.value = v.destination_template || "S01E%02d";
          if (priorityEl) priorityEl.value = String(v.priority ?? 100);
          const rulesContainer = group.querySelector("[data-rules]");
          rulesContainer.replaceChildren();
          (v.rules || []).forEach((r) => {
            rulesContainer.insertAdjacentHTML("beforeend", ruleMarkup());
            const ruleEl = rulesContainer.lastElementChild;
            ruleEl.querySelector('[data-field="rule_pattern"]').value = r.source_pattern || "";
            ruleEl.querySelector('[data-field="rule_output"]').value = r.output_kind || "strm";
            ruleEl.querySelector('[data-field="rule_suffix"]').value = r.target_suffix || ".strm";
            ruleEl.querySelector('[data-field="rule_offset"]').value = String(r.episode_offset ?? 0);
          });
        });
        renumber();
      }

      if (mappings && Array.isArray(draft.path_mappings)) {
        mappings.replaceChildren();
        draft.path_mappings.forEach((m) => {
          mappings.insertAdjacentHTML(
            "beforeend",
            `<div class="mapping-row"><label>服务器源前缀<input name="mapping_source"></label><label>媒体服务器前缀<input name="mapping_media"></label><button type="button" data-remove-mapping>删除</button></div>`,
          );
          const row = mappings.lastElementChild;
          row.querySelector("input[name='mapping_source']").value = m.source_prefix || "";
          row.querySelector("input[name='mapping_media']").value = m.media_prefix || "";
        });
        renumberMappings();
      }
      taskForm.dispatchEvent(new Event("input", { bubbles: true }));
    }

    function renderAIResult(data) {
      if (!aiResult) return;
      aiResult.replaceChildren();
      aiResult.hidden = false;

      if (data.tmdb_selected) {
        const tmdbRow = document.createElement("div");
        tmdbRow.className = "ai-result-meta";
        const badge = document.createElement("span");
        badge.className = "action-tag";
        badge.textContent = `TMDB #${data.tmdb_selected.id}`;
        const title = document.createElement("strong");
        title.textContent = `${data.tmdb_selected.name}${data.tmdb_selected.year ? ` (${data.tmdb_selected.year})` : ""}`;
        tmdbRow.append(badge, title);
        if (data.reused_existing_directory) {
          const reused = document.createElement("span");
          reused.className = "state running";
          reused.textContent = "已复用已有剧集目录";
          reused.title = data.reused_existing_directory;
          tmdbRow.append(reused);
        }
        aiResult.append(tmdbRow);
      }

      if (data.reasoning) {
        const reason = document.createElement("p");
        reason.className = "ai-result-reason";
        reason.textContent = data.reasoning;
        aiResult.append(reason);
      }

      if (data.plan_summary) {
        const summary = document.createElement("p");
        summary.className = "muted ai-result-stats";
        summary.textContent = `试算匹配：预计处理 ${data.plan_summary.create_count} 个目标 · 忽略 ${data.plan_summary.ignored_count} 条` +
          (data.plan_summary.conflict_count ? ` · 冲突 ${data.plan_summary.conflict_count} 条` : "");
        aiResult.append(summary);
      }

      if (Array.isArray(data.validation_warnings) && data.validation_warnings.length) {
        const warn = document.createElement("p");
        warn.className = "ai-result-warn";
        warn.textContent = `提示：${data.validation_warnings.join("；")}`;
        aiResult.append(warn);
      }

      if (Array.isArray(data.tmdb_candidates) && data.tmdb_candidates.length > 1) {
        const switchRow = document.createElement("div");
        switchRow.className = "ai-tmdb-candidates";
        const label = document.createElement("span");
        label.className = "muted";
        label.textContent = "切换 TMDB 候选：";
        switchRow.append(label);
        data.tmdb_candidates.forEach((cand) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "chip-button";
          if (data.tmdb_selected && cand.id === data.tmdb_selected.id) {
            btn.classList.add("active");
            btn.disabled = true;
          }
          btn.textContent = `${cand.name}${cand.year ? ` (${cand.year})` : ""}`;
          btn.addEventListener("click", () => runAIFill(cand.id));
          switchRow.append(btn);
        });
        aiResult.append(switchRow);
      }
    }

    async function runAIFill(explicitTmdbId = null) {
      const sourcePath = (sourceInput?.value || "").trim();
      if (!sourcePath) {
        setAIStatus("请先通过上方「选择目录」选定源视频目录。", "invalid");
        return;
      }
      if (aiFillBtn) {
        aiFillBtn.disabled = true;
        aiFillBtn.textContent = "分析中…";
      }
      setAIStatus("正在扫描文件名、查询 TMDB 并结合你的命名习惯生成配置…");
      try {
        const body = {
          source_root: sourcePath,
          user_hint: (aiHintInput?.value || "").trim(),
        };
        if (explicitTmdbId !== null) body.tmdb_id = explicitTmdbId;
        const response = await fetch("/api/ai/suggest-task", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        const data = await response.json();
        if (!response.ok) {
          setAIStatus(data.message || "AI 填充失败，请检查模型配置或稍后重试。", "invalid");
          return;
        }
        applyAIDraftToForm(data.draft);
        setAIStatus("已回填第 1~3 步配置，关闭弹窗即可核对或直接预览。", "existing");
        if (aiApplyDoneBtn) aiApplyDoneBtn.hidden = false;
        renderAIResult(data);
      } catch {
        setAIStatus("网络错误或请求超时，请稍后重试。", "invalid");
      } finally {
        if (aiFillBtn) {
          aiFillBtn.disabled = false;
          aiFillBtn.textContent = "生成并回填";
        }
      }
    }

    aiFillBtn?.addEventListener("click", () => runAIFill(null));
    aiHintInput?.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        runAIFill(null);
      }
    });

    const prefsDialog = document.querySelector("#ai-preferences-dialog");
    const prefsOpenBtn = document.querySelector("#ai-prefs-open");
    const prefsTextarea = document.querySelector("#ai-prefs-textarea");
    const prefsTemplateBtn = document.querySelector("#ai-prefs-template");
    const prefsSummarizeBtn = document.querySelector("#ai-prefs-summarize");
    const prefsSaveBtn = document.querySelector("#ai-prefs-save");
    const prefsStatus = document.querySelector("#ai-prefs-status");

    if (prefsDialog && prefsOpenBtn) {
      prefsOpenBtn.addEventListener("click", () => {
        if (prefsStatus) prefsStatus.textContent = "";
        prefsDialog.showModal();
      });
      prefsDialog.querySelectorAll("[data-ai-prefs-close]").forEach((btn) => {
        btn.addEventListener("click", () => prefsDialog.close());
      });
      prefsDialog.addEventListener("click", (event) => {
        if (event.target === prefsDialog) prefsDialog.close();
      });
      prefsTemplateBtn?.addEventListener("click", () => {
        if (prefsTextarea) prefsTextarea.value = prefsTemplateBtn.dataset.template || "";
        if (prefsStatus) prefsStatus.textContent = "已填入推荐模板，按需修改后点击保存。";
      });
      prefsSummarizeBtn?.addEventListener("click", async () => {
        prefsSummarizeBtn.disabled = true;
        if (prefsStatus) prefsStatus.textContent = "正在分析历史任务…";
        try {
          const resp = await fetch("/api/ai/summarize-preferences", { method: "POST" });
          const data = await resp.json();
          if (!resp.ok) {
            if (prefsStatus) prefsStatus.textContent = data.message || "总结失败。";
          } else {
            if (prefsTextarea) prefsTextarea.value = data.naming_preferences || "";
            if (prefsStatus) prefsStatus.textContent = "已根据现有任务生成偏好草稿，请确认后保存。";
          }
        } catch {
          if (prefsStatus) prefsStatus.textContent = "请求失败，请稍后重试。";
        } finally {
          prefsSummarizeBtn.disabled = false;
        }
      });
      prefsSaveBtn?.addEventListener("click", async () => {
        prefsSaveBtn.disabled = true;
        if (prefsStatus) prefsStatus.textContent = "保存中…";
        try {
          const resp = await fetch("/api/ai/preferences", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ naming_preferences: prefsTextarea?.value || "" }),
          });
          const data = await resp.json();
          if (!resp.ok) {
            if (prefsStatus) prefsStatus.textContent = data.message || "保存失败。";
          } else {
            if (prefsStatus) prefsStatus.textContent = "已保存。";
            setTimeout(() => prefsDialog.close(), 350);
          }
        } catch {
          if (prefsStatus) prefsStatus.textContent = "保存失败，请稍后重试。";
        } finally {
          prefsSaveBtn.disabled = false;
        }
      });
    }
  }

  const dialog = document.querySelector("#directory-dialog");
  if (dialog) {
    let scope = "source";
    let target = null;
    let trail = [];
    let currentEntries = [];
    let requestId = 0;
    const currentLabel = dialog.querySelector("#directory-current");
    const list = dialog.querySelector("#directory-list");
    const select = dialog.querySelector("#directory-select");
    const parent = dialog.querySelector("#directory-parent");
    const filterInput = dialog.querySelector("#directory-filter");

    function normalizePath(value) {
      return value.replaceAll("\\", "/").replace(/\/+$/, "");
    }

    function renderEntries() {
      const keyword = (filterInput?.value || "").trim().toLowerCase();
      const filtered = keyword
        ? currentEntries.filter((entry) => entry.name.toLowerCase().includes(keyword))
        : currentEntries;
      if (!currentEntries.length) {
        const empty = document.createElement("p");
        empty.className = "directory-empty";
        empty.textContent = trail.length
          ? "当前目录下没有子目录，可直接点击右下角“选择当前目录”。"
          : "未配置可用的允许根目录。";
        list.replaceChildren(empty);
        return;
      }
      if (!filtered.length) {
        const empty = document.createElement("p");
        empty.className = "directory-empty";
        empty.textContent = `未找到包含“${keyword}”的子目录。`;
        list.replaceChildren(empty);
        return;
      }
      list.replaceChildren(...filtered.map((entry) => {
        const button = document.createElement("button");
        button.type = "button";
        button.innerHTML = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>';
        const label = document.createElement("span");
        label.textContent = entry.name;
        button.append(label);
        button.addEventListener("click", () => browse([...trail, entry]));
        return button;
      }));
    }

    async function fetchDirectories(path = "") {
      const query = new URLSearchParams({ scope });
      if (path) query.set("path", path);
      const response = await fetch(`/api/directories?${query}`);
      if (!response.ok) throw new Error("Directory request failed");
      return response.json();
    }

    async function browse(segments = []) {
      const id = ++requestId;
      const path = segments.at(-1)?.path || "";
      if (filterInput) filterInput.value = "";
      select.disabled = parent.disabled = true;
      list.textContent = "正在读取目录…";
      let entries;
      try {
        entries = await fetchDirectories(path);
      } catch {
        if (id !== requestId) return;
        const retry = document.createElement("button");
        retry.type = "button";
        retry.textContent = "无法读取目录，点击重试";
        retry.onclick = () => browse(segments);
        list.replaceChildren(retry);
        parent.disabled = !segments.length;
        if (segments.length) parent.onclick = () => browse(segments.slice(0, -1));
        return;
      }
      if (id !== requestId) return;
      trail = segments;
      currentEntries = entries;
      select.disabled = parent.disabled = !path;
      parent.onclick = () => browse(trail.slice(0, -1));
      currentLabel.textContent = path || "请选择允许的根目录";
      const breadcrumbs = dialog.querySelector("#directory-breadcrumbs");
      breadcrumbs.replaceChildren();
      ["允许的根目录", ...trail.map((entry) => entry.name)].forEach((name, index) => {
        const crumb = document.createElement("button");
        crumb.type = "button";
        crumb.textContent = name;
        if (index === trail.length) crumb.setAttribute("aria-current", "location");
        crumb.onclick = () => browse(trail.slice(0, index));
        breadcrumbs.append(crumb);
      });
      renderEntries();
    }

    async function openForCurrentValue(initialPath) {
      if (!initialPath) {
        await browse();
        return;
      }
      const normalizedTarget = normalizePath(initialPath).toLowerCase();
      try {
        const roots = await fetchDirectories();
        const matchedRoot = roots.find((entry) => {
          const rootNorm = normalizePath(entry.path).toLowerCase();
          return normalizedTarget === rootNorm || normalizedTarget.startsWith(`${rootNorm}/`);
        });
        if (!matchedRoot) {
          await browse();
          return;
        }
        const resolved = [matchedRoot];
        let current = matchedRoot;
        while (normalizePath(current.path).toLowerCase() !== normalizedTarget) {
          const children = await fetchDirectories(current.path);
          const nextEntry = children.find((entry) => {
            const childNorm = normalizePath(entry.path).toLowerCase();
            return normalizedTarget === childNorm || normalizedTarget.startsWith(`${childNorm}/`);
          });
          if (!nextEntry) break;
          resolved.push(nextEntry);
          current = nextEntry;
        }
        await browse(resolved);
      } catch {
        await browse();
      }
    }

    if (filterInput) {
      filterInput.addEventListener("input", renderEntries);
    }
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
    document.querySelectorAll("[data-directory-picker]").forEach((button) => {
      button.addEventListener("click", () => {
        scope = button.dataset.directoryPicker;
        target = document.querySelector(`#${button.dataset.target}`);
        dialog.showModal();
        openForCurrentValue(target?.value?.trim() || "");
      });
    });
    select.addEventListener("click", () => {
      if (!trail.length || !target) return;
      target.value = trail.at(-1).path;
      target.dispatchEvent(new Event("change", { bubbles: true }));
      dialog.close();
    });
  }

  const destination = document.querySelector("#destination-root");
  const destinationStatus = document.querySelector("#destination-status");
  const createDestinationField = document.querySelector("#create-destination-field");
  if (destination && destinationStatus) {
    let validationTimer;
    let validationId = 0;
    async function validateDestination() {
      const id = ++validationId;
      const path = destination.value;
      if (!path) {
        destinationStatus.textContent = "";
        delete destinationStatus.dataset.status;
        createDestinationField?.classList.remove("is-optional");
        return;
      }
      try {
        const response = await fetch("/api/directories/validate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ scope: "destination", path }),
        });
        const result = await response.json();
        if (id !== validationId || destination.value !== path) return;
        const labels = { existing: "目录已存在", creatable: "可在确认后创建", invalid: "路径无效" };
        destinationStatus.dataset.status = result.status || "invalid";
        destinationStatus.textContent = result.status === "invalid" && result.reason
          ? `路径无效：${result.reason}`
          : (labels[result.status] || "无法验证路径，请重试。");
        createDestinationField?.classList.toggle("is-optional", result.status === "existing");
      } catch {
        if (id !== validationId || destination.value !== path) return;
        destinationStatus.dataset.status = "invalid";
        destinationStatus.textContent = "暂时无法验证。修改路径或移开焦点后重试。";
      }
    }
    destination.addEventListener("input", () => {
      clearTimeout(validationTimer);
      validationTimer = setTimeout(validateDestination, 250);
    });
    destination.addEventListener("change", validateDestination);
    destination.addEventListener("blur", validateDestination);
    if (destination.value) validateDestination();
  }
  } // end initTaskForm

  const themeToggle = document.querySelector("#theme-toggle");
  if (themeToggle) {
    const modes = ["auto", "light", "dark"];
    const labels = { auto: "自动", light: "浅色", dark: "深色" };
    const icons = {
      auto: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>',
      light: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/></svg>',
      dark: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>',
    };
    function currentTheme() {
      const saved = document.documentElement.dataset.theme;
      return saved === "light" || saved === "dark" ? saved : "auto";
    }
    function renderTheme(mode) {
      themeToggle.innerHTML = `${icons[mode]}<span>${labels[mode]}</span>`;
      themeToggle.title = `当前主题：${labels[mode]}（点击切换）`;
    }
    function applyTheme(mode) {
      if (mode === "auto") {
        delete document.documentElement.dataset.theme;
        try { localStorage.removeItem("strmsync-theme"); } catch {}
      } else {
        document.documentElement.dataset.theme = mode;
        try { localStorage.setItem("strmsync-theme", mode); } catch {}
      }
      renderTheme(mode);
    }
    renderTheme(currentTheme());
    themeToggle.addEventListener("click", () => {
      const nextMode = modes[(modes.indexOf(currentTheme()) + 1) % modes.length];
      applyTheme(nextMode);
    });
  }

  const healthIndicator = document.querySelector("#health-indicator");
  if (healthIndicator) {
    const healthText = healthIndicator.querySelector(".health-text") || healthIndicator;
    async function checkHealth() {
      if (document.visibilityState === "hidden") return;
      try {
        const response = await fetch("/health", { cache: "no-store" });
        const ok = response.ok;
        const label = ok ? "服务运行中" : "服务异常";
        healthIndicator.classList.toggle("offline", !ok);
        healthText.textContent = label;
        healthIndicator.title = label;
      } catch {
        healthIndicator.classList.add("offline");
        healthText.textContent = "连接中断";
        healthIndicator.title = "连接中断";
      }
    }
    setInterval(checkHealth, 30000);
  }

  let dashboardController = null;
  let activeEventSource = null;
  let pageAbort = new AbortController();
  let navAbort = null;

  const TASK_SORT_LABELS = {
    updated: "最近更新",
    created: "创建时间",
    scanned: "最近扫描",
    name: "任务名称",
  };

  function initDashboard(signal) {
    dashboardController = null;
    const dashboardToolbar = document.querySelector("#dashboard-toolbar");
    const toolbarToggle = document.querySelector("#toolbar-toggle");
    const toolbarControls = document.querySelector("#toolbar-controls");
    const toolbarResetWrap = document.querySelector("#toolbar-reset-wrap");
    const toolbarResetBtn = document.querySelector("#toolbar-reset");
    const taskSearch = document.querySelector("#task-search");
    const filterButtons = [...document.querySelectorAll("[data-filter]")];
    const viewButtons = [...document.querySelectorAll("[data-view-mode]")];
    const sortPriorityButton = document.querySelector("#task-sort-priority");
    const sortDropdown = document.querySelector("#task-sort-dropdown");
    const sortTrigger = document.querySelector("#task-sort-trigger");
    const sortTriggerLabel = sortTrigger?.querySelector("[data-sort-label]");
    const sortMenu = document.querySelector("#task-sort-menu");
    const sortOptions = [...document.querySelectorAll("[data-sort-option]")];
    const sortDirButton = document.querySelector("#task-sort-dir");
    const cardsWrap = document.querySelector("#task-cards-wrap");
    const taskGrid = document.querySelector("#task-grid");
    const tableWrap = document.querySelector("#task-table-wrap");
    const tableBody = tableWrap?.querySelector("tbody");
    const filterEmpty = document.querySelector("#task-filter-empty");
    if (!dashboardToolbar && !taskGrid && !tableBody) return;

    let activeFilter = "all";
    let priorityFirst = true;
    let currentSortBy = "updated";
    let currentSortDir = "desc";
    let applyTaskSortFn = null;
    let applyTaskFilterFn = null;

    function setSortMenuOpen(open) {
      if (!sortDropdown || !sortTrigger || !sortMenu) return;
      sortDropdown.classList.toggle("open", open);
      sortTrigger.setAttribute("aria-expanded", String(open));
      sortMenu.hidden = !open;
    }

    function syncToolbarResetVisibility() {
      if (!toolbarResetWrap) return;
      const isModified = activeFilter !== "all" || !priorityFirst || currentSortBy !== "updated" || currentSortDir !== "desc";
      toolbarResetWrap.hidden = !isModified;
    }

    if (dashboardToolbar && toolbarToggle) {
      function setToolbarOpen(open) {
        dashboardToolbar.classList.toggle("controls-open", open);
        toolbarToggle.setAttribute("aria-expanded", String(open));
        toolbarToggle.setAttribute("aria-label", open ? "收起视图与筛选选项" : "展开视图与筛选选项");
        if (!open) setSortMenuOpen(false);
      }
      toolbarToggle.addEventListener("click", (event) => {
        event.stopPropagation();
        setToolbarOpen(!dashboardToolbar.classList.contains("controls-open"));
      });
      document.addEventListener("click", (event) => {
        if (sortDropdown?.classList.contains("open") && !sortDropdown.contains(event.target)) {
          setSortMenuOpen(false);
        }
        if (!dashboardToolbar.classList.contains("controls-open")) return;
        if (toolbarControls?.contains(event.target) || toolbarToggle.contains(event.target)) return;
        setToolbarOpen(false);
      }, { signal });
      document.addEventListener("keydown", (event) => {
        if (event.key !== "Escape") return;
        if (sortDropdown?.classList.contains("open")) {
          setSortMenuOpen(false);
          sortTrigger?.focus();
          return;
        }
        if (dashboardToolbar.classList.contains("controls-open")) {
          setToolbarOpen(false);
          toolbarToggle.focus();
        }
      }, { signal });
    }

    if (sortTrigger && sortDirButton && (taskGrid || tableBody)) {
      ({ priorityFirst, sortBy: currentSortBy, sortDir: currentSortDir } = loadTaskSortPreference());

      function renderSortControls() {
        sortTrigger.dataset.sortValue = currentSortBy;
        if (sortTriggerLabel) sortTriggerLabel.textContent = TASK_SORT_LABELS[currentSortBy] || currentSortBy;
        sortOptions.forEach((option) => {
          const selected = option.dataset.sortOption === currentSortBy;
          option.classList.toggle("active", selected);
          option.setAttribute("aria-selected", String(selected));
        });
        if (sortPriorityButton) {
          sortPriorityButton.classList.toggle("active", priorityFirst);
          sortPriorityButton.setAttribute("aria-pressed", String(priorityFirst));
        }
        const isAsc = currentSortDir === "asc";
        sortDirButton.dataset.sortDir = currentSortDir;
        const label = isAsc ? "正序" : "倒序";
        const title = isAsc ? "当前：正序（点击切换倒序）" : "当前：倒序（点击切换正序）";
        sortDirButton.title = title;
        sortDirButton.setAttribute("aria-label", title);
        const span = sortDirButton.querySelector("span");
        if (span) span.textContent = label;
      }

      function applyTaskSort(persist = false) {
        renderSortControls();
        const sortSpec = { priorityFirst, sortBy: currentSortBy, sortDir: currentSortDir };
        sortTaskContainer(taskGrid, ":scope > [data-task-card]", sortSpec);
        sortTaskContainer(tableBody, ":scope > [data-task-row]", sortSpec);
        syncToolbarResetVisibility();
        if (persist) saveTaskSortPreference(priorityFirst, currentSortBy, currentSortDir);
      }

      applyTaskSortFn = applyTaskSort;
      applyTaskSort(false);

      sortPriorityButton?.addEventListener("click", () => {
        priorityFirst = !priorityFirst;
        applyTaskSort(true);
      });

      sortTrigger.addEventListener("click", (event) => {
        event.stopPropagation();
        setSortMenuOpen(!sortDropdown?.classList.contains("open"));
      });

      sortOptions.forEach((option) => {
        option.addEventListener("click", (event) => {
          event.stopPropagation();
          const nextBy = option.dataset.sortOption;
          setSortMenuOpen(false);
          if (!nextBy || !TASK_SORT_FIELDS.has(nextBy)) return;
          currentSortBy = nextBy;
          currentSortDir = defaultSortDir(currentSortBy);
          applyTaskSort(true);
        });
      });

      sortDirButton.addEventListener("click", () => {
        currentSortDir = currentSortDir === "desc" ? "asc" : "desc";
        applyTaskSort(true);
      });
    }

    if (viewButtons.length && cardsWrap && tableWrap) {
      function applyViewMode(mode) {
        const normalized = mode === "table" ? "table" : "cards";
        cardsWrap.hidden = normalized !== "cards";
        tableWrap.hidden = normalized !== "table";
        viewButtons.forEach((button) => {
          const active = button.dataset.viewMode === normalized;
          button.classList.toggle("active", active);
          button.setAttribute("aria-pressed", String(active));
        });
        try { localStorage.setItem("strmsync-view", normalized); } catch {}
      }
      let initialView = "cards";
      try {
        const savedView = localStorage.getItem("strmsync-view");
        if (savedView === "table" || savedView === "cards") initialView = savedView;
      } catch {}
      applyViewMode(initialView);
      viewButtons.forEach((button) => {
        button.addEventListener("click", () => applyViewMode(button.dataset.viewMode));
      });
    }

    if ((taskGrid || tableBody) && (taskSearch || filterButtons.length)) {
      function matchesItem(element, keyword) {
        const matchesKeyword = !keyword || (element.dataset.search || "").includes(keyword);
        const matchesState = activeFilter === "all" ||
          (activeFilter === "issue"
            ? element.dataset.issue === "true"
            : element.dataset.state === activeFilter);
        return matchesKeyword && matchesState;
      }
      function applyTaskFilter() {
        const keyword = (taskSearch?.value || "").trim().toLowerCase();
        let visible = 0;
        const liveCards = taskGrid ? [...taskGrid.querySelectorAll(":scope > [data-task-card]")] : [];
        const liveRows = tableBody ? [...tableBody.querySelectorAll(":scope > [data-task-row]")] : [];
        liveCards.forEach((card) => {
          const show = matchesItem(card, keyword);
          card.hidden = !show;
          if (show) visible += 1;
        });
        liveRows.forEach((row) => {
          row.hidden = !matchesItem(row, keyword);
        });
        if (filterEmpty) filterEmpty.hidden = visible > 0;
        syncToolbarResetVisibility();
      }
      applyTaskFilterFn = applyTaskFilter;
      taskSearch?.addEventListener("input", applyTaskFilter);
      filterButtons.forEach((button) => {
        button.addEventListener("click", () => {
          activeFilter = button.dataset.filter || "all";
          filterButtons.forEach((item) => item.classList.toggle("active", item === button));
          applyTaskFilter();
        });
      });
    }

    toolbarResetBtn?.addEventListener("click", () => {
      activeFilter = "all";
      filterButtons.forEach((item) => item.classList.toggle("active", item.dataset.filter === "all"));
      priorityFirst = true;
      currentSortBy = "updated";
      currentSortDir = "desc";
      applyTaskSortFn?.(true);
      applyTaskFilterFn?.();
    });
    syncToolbarResetVisibility();

    dashboardController = {
      refresh() {
        applyTaskSortFn?.(false);
        applyTaskFilterFn?.();
      },
    };
  }

  function syncTargetsToggleButton() {
    const button = document.querySelector("#toggle-all-targets");
    const container = document.querySelector("#managed-targets");
    if (!button || !container) return;
    const items = [...container.querySelectorAll("details[data-target-key]")];
    if (!items.length) {
      button.hidden = true;
      return;
    }
    button.hidden = false;
    const anyOpen = items.some((item) => item.open);
    button.textContent = anyOpen ? "全部收起" : "全部展开";
    button.setAttribute("aria-expanded", String(anyOpen));
  }

  function initManagedTargets(signal) {
    const button = document.querySelector("#toggle-all-targets");
    const container = document.querySelector("#managed-targets");
    if (!button || !container) return;
    syncTargetsToggleButton();
    button.addEventListener("click", () => {
      const items = [...container.querySelectorAll("details[data-target-key]")];
      if (!items.length) return;
      const shouldOpen = !items.some((item) => item.open);
      items.forEach((item) => { item.open = shouldOpen; });
      syncTargetsToggleButton();
    }, { signal });
    container.addEventListener("toggle", () => {
      syncTargetsToggleButton();
    }, { capture: true, signal });
  }

  function initTaskEvents() {
    const status = document.querySelector("[data-task-events]");
    if (!status || !window.EventSource) return;
    const stream = new EventSource(status.dataset.taskEvents);
    activeEventSource = stream;
    const setLiveStatus = (text, state) => {
      const liveEl = document.querySelector("[data-task-events]");
      if (!liveEl) return;
      const liveText = liveEl.querySelector(".live-text") || liveEl;
      liveText.textContent = text;
      liveEl.dataset.liveState = state;
    };
    stream.addEventListener("task", (event) => {
      const data = JSON.parse(event.data);
      const latestLabel = data.latest_status ? (RUN_STATUS_LABELS[data.latest_status] || data.latest_status) : "";
      setLiveStatus(
        `实时状态：${data.enabled ? "运行中" : "已暂停"} · 已管理 ${data.managed_target_count} 个目标${latestLabel ? ` · 最近结果 ${latestLabel}` : ""}`,
        "connected",
      );
      const stateBadge = document.querySelector("#task-state-badge");
      if (stateBadge) {
        const scanning = data.latest_status === "running";
        stateBadge.className = `state ${scanning ? "active" : (data.enabled ? "running" : "paused")}`;
        stateBadge.textContent = scanning ? "扫描中" : (data.enabled ? "运行中" : "已暂停");
      }
      const activeSidebarDot = document.querySelector(".sidebar-task.active .sidebar-dot");
      if (activeSidebarDot) {
        const scanning = data.latest_status === "running";
        activeSidebarDot.className = `sidebar-dot ${scanning ? "dot-active" : (data.enabled ? "dot-running" : "dot-paused")}`;
      }
      const activeSidebarMeta = document.querySelector(".sidebar-task.active .sidebar-task-meta");
      if (activeSidebarMeta && data.managed_target_count !== undefined) {
        activeSidebarMeta.textContent = String(data.managed_target_count);
      }
      const targetCount = document.querySelector("#managed-target-count");
      if (targetCount && data.managed_target_count !== undefined) {
        targetCount.textContent = String(data.managed_target_count);
      }
      const latestRunCell = document.querySelector("[data-latest-run]");
      if (latestRunCell) {
        if (data.latest_status) {
          const badge = document.createElement("span");
          badge.className = `state ${RUN_STATUS_TONES[data.latest_status] || "paused"}`;
          badge.dataset.status = data.latest_status;
          badge.textContent = latestLabel;
          const nodes = [badge];
          if (data.latest_started_at) {
            const time = document.createElement("time");
            time.setAttribute("datetime", data.latest_started_at);
            time.dataset.localtime = "";
            time.dataset.compactTime = "";
            time.textContent = data.latest_started_at;
            nodes.push(time);
          }
          latestRunCell.replaceChildren(...nodes);
          formatLocalTimes(latestRunCell);
        } else {
          const muted = document.createElement("span");
          muted.className = "muted";
          muted.textContent = "尚未运行";
          latestRunCell.replaceChildren(muted);
        }
      }
      const intervalCell = document.querySelector("[data-schedule-interval] dd");
      if (intervalCell) {
        if (data.interval_seconds !== null && data.interval_seconds !== undefined) {
          intervalCell.textContent = `${data.interval_seconds} 秒`;
        } else {
          const muted = document.createElement("span");
          muted.className = "muted";
          muted.textContent = "未设置";
          intervalCell.replaceChildren(muted);
        }
      }
      const nextRunCell = document.querySelector("[data-schedule-next] dd");
      if (nextRunCell) {
        if (data.enabled && data.next_run_at) {
          const time = document.createElement("time");
          time.setAttribute("datetime", data.next_run_at);
          time.dataset.localtime = "";
          time.textContent = data.next_run_at;
          nextRunCell.replaceChildren(time);
          formatLocalTimes(nextRunCell);
        } else {
          const muted = document.createElement("span");
          muted.className = "muted";
          muted.textContent = "暂停中";
          nextRunCell.replaceChildren(muted);
        }
      }
    });
    stream.addEventListener("history", (event) => {
      const history = document.querySelector("#run-history");
      if (!history) return;
      const openKeys = new Set([...history.querySelectorAll("[data-log-key][open]")]
        .map((item) => item.dataset.logKey));
      history.innerHTML = JSON.parse(event.data);
      formatLocalTimes(history);
      history.querySelectorAll("[data-log-key]").forEach((item) => {
        item.open = openKeys.has(item.dataset.logKey);
      });
    });
    stream.addEventListener("targets", (event) => {
      const targetsContainer = document.querySelector("#managed-targets");
      if (!targetsContainer) return;
      const closedKeys = new Set(
        [...targetsContainer.querySelectorAll("details[data-target-key]:not([open])")]
          .map((item) => item.dataset.targetKey)
      );
      targetsContainer.innerHTML = JSON.parse(event.data);
      targetsContainer.querySelectorAll("details[data-target-key]").forEach((item) => {
        item.open = !closedKeys.has(item.dataset.targetKey);
      });
      syncTargetsToggleButton();
    });
    stream.addEventListener("removed", () => {
      stream.close();
      setLiveStatus("任务已删除。", "closed");
    });
    stream.onerror = () => { setLiveStatus("实时状态连接中断，浏览器将自动重连。", "error"); };
  }

  function cleanupPage() {
    pageAbort.abort();
    pageAbort = new AbortController();
    if (activeEventSource) {
      activeEventSource.close();
      activeEventSource = null;
    }
    dashboardController = null;
  }

  function initPage({ skipSidebar = false } = {}) {
    formatLocalTimes();
    if (!skipSidebar) initSidebar(false);
    initTaskForm();
    initDashboard(pageAbort.signal);
    initManagedTargets(pageAbort.signal);
    initTaskEvents();
  }

  function syncSidebarFromDoc(newDoc) {
    const shell = document.querySelector(".shell");
    const topbarInner = document.querySelector(".topbar-inner");
    const currentSidebar = shell?.querySelector("aside.sidebar");
    const incomingSidebar = newDoc.querySelector("aside.sidebar");
    const nextHasSidebar = Boolean(incomingSidebar);

    topbarInner?.classList.toggle("topbar-fluid", nextHasSidebar);
    shell?.classList.toggle("shell-with-sidebar", nextHasSidebar);
    shell?.classList.toggle("shell-no-sidebar", !nextHasSidebar);

    if (currentSidebar && incomingSidebar) {
      const currentItems = [...currentSidebar.querySelectorAll(".sidebar-task")];
      const incomingItems = [...incomingSidebar.querySelectorAll(".sidebar-task")];
      const incomingByHref = new Map(incomingItems.map((el) => [el.getAttribute("href"), el]));
      const sameSet = currentItems.length === incomingItems.length &&
        currentItems.every((el) => incomingByHref.has(el.getAttribute("href")));

      if (sameSet) {
        currentItems.forEach((item) => {
          const match = incomingByHref.get(item.getAttribute("href"));
          if (!match) return;
          const isActive = match.classList.contains("active");
          item.classList.toggle("active", isActive);
          if (isActive) item.setAttribute("aria-current", "page");
          else item.removeAttribute("aria-current");
          const curDot = item.querySelector(".sidebar-dot");
          const newDot = match.querySelector(".sidebar-dot");
          if (curDot && newDot) curDot.className = newDot.className;
          const curMeta = item.querySelector(".sidebar-task-meta");
          const newMeta = match.querySelector(".sidebar-task-meta");
          if (curMeta && newMeta) curMeta.textContent = newMeta.textContent;
          for (const attr of ["data-status-rank", "data-updated", "data-scanned"]) {
            const val = match.getAttribute(attr);
            if (val !== null) item.setAttribute(attr, val);
          }
        });
        const curCount = currentSidebar.querySelector(".sidebar-count");
        const newCount = incomingSidebar.querySelector(".sidebar-count");
        if (curCount && newCount) curCount.textContent = newCount.textContent;
        scrollSidebarToActive(true);
        return true; // preserved existing sidebar DOM
      }
      currentSidebar.replaceWith(document.importNode(incomingSidebar, true));
      return false;
    }

    if (!currentSidebar && incomingSidebar && shell) {
      shell.prepend(document.importNode(incomingSidebar, true));
      return false;
    }
    if (currentSidebar && !incomingSidebar) {
      currentSidebar.remove();
      return true;
    }
    return true;
  }

  function isPjaxEligibleUrl(url) {
    if (url.origin !== window.location.origin) return false;
    const path = url.pathname;
    return path === "/" || path === "/tasks/new" || /^\/tasks\/\d+(?:\/(?:edit|preview|cleanup))?$/.test(path);
  }

  async function navigateTo(rawHref, { pushHistory = true, scrollTop = true } = {}) {
    let url;
    try {
      url = new URL(rawHref, window.location.href);
    } catch {
      window.location.href = rawHref;
      return;
    }
    if (!isPjaxEligibleUrl(url)) {
      window.location.href = url.href;
      return;
    }
    if (pushHistory && url.href === window.location.href) return;

    navAbort?.abort();
    const controller = new AbortController();
    navAbort = controller;
    startProgress();

    try {
      const response = await fetch(url.href, {
        headers: { "X-StrmSync-Partial": "1" },
        credentials: "same-origin",
        signal: controller.signal,
      });
      const contentType = response.headers.get("content-type") || "";
      const finalUrl = new URL(response.url || url.href, window.location.href);
      if (!response.ok || !contentType.includes("text/html") || !isPjaxEligibleUrl(finalUrl)) {
        window.location.href = finalUrl.href;
        return;
      }
      const html = await response.text();
      if (controller.signal.aborted) return;
      const newDoc = new DOMParser().parseFromString(html, "text/html");
      const newMain = newDoc.querySelector("main");
      const currentMain = document.querySelector("main");
      if (!newMain || !currentMain) {
        window.location.href = finalUrl.href;
        return;
      }

      cleanupPage();
      if (pushHistory) {
        history.pushState({ pjax: true }, "", finalUrl.pathname + finalUrl.search + finalUrl.hash);
      }
      document.title = newDoc.title || document.title;
      const sidebarPreserved = syncSidebarFromDoc(newDoc);
      currentMain.innerHTML = newMain.innerHTML;
      initPage({ skipSidebar: sidebarPreserved });
      if (scrollTop) window.scrollTo(0, 0);
    } catch (error) {
      if (error?.name === "AbortError") return;
      window.location.href = url.href;
    } finally {
      if (navAbort === controller) {
        navAbort = null;
        finishProgress();
      }
    }
  }

  function patchDashboard(newDoc) {
    const main = document.querySelector("main");
    if (!main) return false;
    const newSummary = newDoc.querySelector(".overview-summary");
    const curSummary = main.querySelector(".overview-summary");
    const newGrid = newDoc.querySelector("#task-grid");
    const curGrid = main.querySelector("#task-grid");
    const newTbody = newDoc.querySelector("#task-table-wrap tbody");
    const curTbody = main.querySelector("#task-table-wrap tbody");
    if (!newGrid || !curGrid) return false;
    if (curSummary && newSummary) curSummary.innerHTML = newSummary.innerHTML;
    curGrid.innerHTML = newGrid.innerHTML;
    if (curTbody && newTbody) curTbody.innerHTML = newTbody.innerHTML;
    formatLocalTimes(main);
    dashboardController?.refresh();
    return true;
  }

  function patchTaskDetail(newDoc) {
    const main = document.querySelector("main");
    if (!main) return false;
    const newControls = newDoc.querySelector(".controls");
    const curControls = main.querySelector(".controls");
    const newCols = newDoc.querySelector(".detail-columns");
    const curCols = main.querySelector(".detail-columns");
    if (!newControls || !curControls || !newCols || !curCols) return false;

    const openLogs = new Set([...main.querySelectorAll("#run-history [data-log-key][open]")]
      .map((item) => item.dataset.logKey));
    const closedTargets = new Set(
      [...main.querySelectorAll("#managed-targets details[data-target-key]:not([open])")]
        .map((item) => item.dataset.targetKey)
    );

    const newBadge = newDoc.querySelector("#task-state-badge");
    const curBadge = main.querySelector("#task-state-badge");
    if (curBadge && newBadge) curBadge.replaceWith(document.importNode(newBadge, true));

    curControls.innerHTML = newControls.innerHTML;
    const newMissing = newDoc.querySelector("#source-missing-slot");
    const curMissing = main.querySelector("#source-missing-slot");
    if (curMissing && newMissing) curMissing.innerHTML = newMissing.innerHTML;
    curCols.innerHTML = newCols.innerHTML;

    const newTargets = newDoc.querySelector("#managed-targets");
    const curTargets = main.querySelector("#managed-targets");
    if (curTargets && newTargets) {
      curTargets.innerHTML = newTargets.innerHTML;
      curTargets.querySelectorAll("details[data-target-key]").forEach((item) => {
        item.open = !closedTargets.has(item.dataset.targetKey);
      });
      syncTargetsToggleButton();
    }

    const newHistory = newDoc.querySelector("#run-history");
    const curHistory = main.querySelector("#run-history");
    if (curHistory && newHistory) {
      curHistory.innerHTML = newHistory.innerHTML;
      curHistory.querySelectorAll("[data-log-key]").forEach((item) => {
        item.open = openLogs.has(item.dataset.logKey);
      });
    }

    syncSidebarFromDoc(newDoc);
    formatLocalTimes(main);
    return true;
  }

  async function handleAsyncAction(form, submitter) {
    if (form.dataset.asyncBusy === "true") return;
    form.dataset.asyncBusy = "true";
    const originalHtml = submitter ? submitter.innerHTML : "";
    if (submitter) {
      submitter.disabled = true;
      submitter.textContent = form.dataset.busy || "处理中…";
    }
    try {
      const response = await fetch(form.action, {
        method: "POST",
        body: new FormData(form),
        headers: { "X-StrmSync-Partial": "1" },
        credentials: "same-origin",
      });
      const contentType = response.headers.get("content-type") || "";
      const finalUrl = new URL(response.url || window.location.href, window.location.href);
      if (!response.ok || !contentType.includes("text/html") || !isPjaxEligibleUrl(finalUrl)) {
        window.location.href = finalUrl.href;
        return;
      }
      const html = await response.text();
      const newDoc = new DOMParser().parseFromString(html, "text/html");
      const notice = extractNotice(newDoc);
      const mode = form.dataset.asyncAction;
      let patched = false;
      if (mode === "dashboard") patched = patchDashboard(newDoc);
      else if (mode === "detail") patched = patchTaskDetail(newDoc);

      if (!patched) {
        const newMain = newDoc.querySelector("main");
        const curMain = document.querySelector("main");
        if (newMain && curMain) {
          cleanupPage();
          if (finalUrl.href !== window.location.href) {
            history.replaceState(
              { pjax: true },
              "",
              finalUrl.pathname + finalUrl.search + finalUrl.hash,
            );
          }
          document.title = newDoc.title || document.title;
          const sidebarPreserved = syncSidebarFromDoc(newDoc);
          curMain.innerHTML = newMain.innerHTML;
          initPage({ skipSidebar: sidebarPreserved });
        }
      }
      if (notice) showToast(notice.text, notice.tone);
    } catch {
      if (submitter) {
        submitter.disabled = false;
        submitter.innerHTML = originalHtml;
      }
      showToast("操作失败，请检查网络连接后重试。", "danger");
    } finally {
      delete form.dataset.asyncBusy;
    }
  }

  const confirmDialog = document.querySelector("#confirm-dialog");
  const confirmMessage = document.querySelector("#confirm-message");
  const confirmAccept = document.querySelector("#confirm-accept");
  let pendingForm = null;

  if (confirmDialog && confirmMessage && confirmAccept) {
    confirmDialog.querySelectorAll("[data-confirm-cancel]").forEach((button) => {
      button.addEventListener("click", () => {
        pendingForm = null;
        confirmDialog.close();
      });
    });
    confirmDialog.addEventListener("click", (event) => {
      if (event.target === confirmDialog) {
        pendingForm = null;
        confirmDialog.close();
      }
    });
    confirmAccept.addEventListener("click", () => {
      const targetForm = pendingForm;
      pendingForm = null;
      confirmDialog.close();
      if (!targetForm) return;
      targetForm.dataset.confirmedOnce = "true";
      targetForm.requestSubmit();
    });
  }

  async function copyTextToClipboard(text) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {}
    }
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.className = "clipboard-sink";
    textarea.setAttribute("readonly", "");
    document.body.append(textarea);
    textarea.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    } finally {
      textarea.remove();
    }
    return ok;
  }

  document.addEventListener("click", (event) => {
    const noticeClose = event.target?.closest?.("[data-notice] .notice-close");
    if (noticeClose) {
      noticeClose.closest("[data-notice]")?.remove();
      return;
    }

    const copyBtn = event.target?.closest?.("[data-copy-text]");
    if (copyBtn) {
      const value = copyBtn.getAttribute("data-copy-text") || "";
      const label = copyBtn.getAttribute("data-copy-label") || "路径";
      if (!value) return;
      copyTextToClipboard(value).then((ok) => {
        if (!ok) {
          showToast("复制失败，请手动选中复制。", "danger");
          return;
        }
        const originalSvg = copyBtn.dataset.originalSvg || copyBtn.innerHTML;
        copyBtn.dataset.originalSvg = originalSvg;
        copyBtn.classList.add("copied");
        copyBtn.innerHTML = '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>';
        showToast(`已复制${label}路径`, "success");
        clearTimeout(Number(copyBtn.dataset.copyTimer || 0));
        copyBtn.dataset.copyTimer = String(setTimeout(() => {
          copyBtn.classList.remove("copied");
          copyBtn.innerHTML = originalSvg;
        }, 1500));
      });
      return;
    }

    const link = event.target?.closest?.("a[href]");
    if (link) {
      if (
        event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey ||
        link.hasAttribute("download") ||
        link.hasAttribute("data-no-pjax") ||
        (link.target && link.target !== "_self")
      ) {
        return;
      }
      let targetUrl;
      try {
        targetUrl = new URL(link.href, window.location.href);
      } catch {
        return;
      }
      if (!isPjaxEligibleUrl(targetUrl)) return;
      event.preventDefault();
      navigateTo(targetUrl.href);
      return;
    }

    const card = event.target?.closest?.("[data-card-href]");
    if (card) {
      if (event.target.closest("a, button, form, input, select, summary")) return;
      if (window.getSelection()?.toString()) return;
      const href = card.dataset.cardHref;
      if (!href) return;
      if (event.metaKey || event.ctrlKey || event.shiftKey) {
        window.open(href, "_blank", "noopener");
      } else {
        navigateTo(href);
      }
    }
  });

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;

    if (form.matches("form[data-confirm]")) {
      if (form.dataset.confirmedOnce === "true") {
        delete form.dataset.confirmedOnce;
      } else if (confirmDialog && confirmMessage) {
        event.preventDefault();
        pendingForm = form;
        confirmMessage.textContent = form.dataset.confirm || "确认执行此操作？";
        confirmDialog.showModal();
        return;
      } else if (!window.confirm(form.dataset.confirm)) {
        event.preventDefault();
        return;
      }
    }

    if (event.defaultPrevented) return;

    if (form.matches("form[data-async-action]")) {
      event.preventDefault();
      const submitter = event.submitter || form.querySelector('button[type="submit"]');
      handleAsyncAction(form, submitter);
      return;
    }

    if (form.matches("form[data-busy]")) {
      const submitter = event.submitter || form.querySelector('button[type="submit"]');
      if (submitter && !submitter.disabled) {
        submitter.disabled = true;
        submitter.textContent = form.dataset.busy || "处理中…";
      }
    }
  });

  window.addEventListener("popstate", () => {
    const currentUrl = new URL(window.location.href);
    if (isPjaxEligibleUrl(currentUrl)) {
      navigateTo(currentUrl.href, { pushHistory: false, scrollTop: false });
    } else {
      window.location.reload();
    }
  });

  window.addEventListener("beforeunload", cleanupPage);

  initPage();
})();
