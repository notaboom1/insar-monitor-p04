"use strict";
function rasterReportSummary(report) {
  const statuses = ["RASTER_AOI_SIGNAL_SUPPORT_DIAGNOSED_NOT_INSAR_READY", "RASTER_AOI_SIGNAL_SUPPORT_INCOMPLETE_NOT_INSAR_READY"];
  if (!report || !statuses.includes(report.status) || report.scientific_validation !== "NOT_VALIDATED") {
    throw new Error("Оберіть звіт перевірки наявності сигналу, створений програмою.");
  }
  const keys = ["aoi_pixel_centres", "outside_aoi_pixel_centres", "inside_signal_present", "inside_zero_complex_amplitude"];
  const counts = {};
  for (const key of keys) counts[key] = report[key];
  counts.inside_signal_nodata = report.inside_signal_nodata ?? 0;
  if (Object.values(counts).some(value => !Number.isSafeInteger(value) || value < 0 || value > 16000000)) {
    throw new Error("Звіт має некоректні кількості пікселів.");
  }
  if (counts.inside_signal_present + counts.inside_zero_complex_amplitude + counts.inside_signal_nodata !== counts.aoi_pixel_centres) {
    throw new Error("Кількості пікселів у звіті не узгоджуються.");
  }
  if (!Array.isArray(report.shape_lines_samples) || report.shape_lines_samples.length !== 2 ||
      report.shape_lines_samples.some(value => !Number.isSafeInteger(value) || value <= 0) ||
      report.shape_lines_samples[0] * report.shape_lines_samples[1] !== counts.aoi_pixel_centres + counts.outside_aoi_pixel_centres) {
    throw new Error("Розміри растра не узгоджуються з підсумками.");
  }
  if (!["ENVI_HEADER_GRIDS_MATCH_DECLARATION", "CALLER_DECLARED_NOT_VERIFIED"].includes(report.grid_alignment)) {
    throw new Error("У звіті не вказано відомий результат перевірки сітки.");
  }
  return {counts, gridVerified: report.grid_alignment === "ENVI_HEADER_GRIDS_MATCH_DECLARATION"};
}
function rasterVerificationSummary(report, digest) {
  const statuses = ["RASTER_REPORT_INPUT_HASHES_VERIFIED_NOT_INSAR_READY", "RASTER_REPORT_INPUTS_CHANGED_OR_MISSING"];
  if (!report || !statuses.includes(report.status) || report.scientific_validation !== "NOT_VALIDATED" ||
      !/^[0-9a-f]{64}$/.test(report.report_sha256) || report.report_sha256 !== digest) {
    throw new Error("Перевірка не стосується відкритого звіту або має невідомий формат.");
  }
  const checks = report.input_checks;
  if (!Array.isArray(checks) || checks.length < 1 || checks.length > 64 ||
      checks.some(item => !item || typeof item.path !== "string" || !["MATCH", "MISSING", "HASH_MISMATCH", "CHANGED_DURING_VERIFICATION"].includes(item.result))) {
    throw new Error("Некоректний перелік перевірених файлів.");
  }
  const failures = checks.filter(item => item.result !== "MATCH");
  if (report.failed_input_checks !== failures.length || (failures.length === 0) !== (report.status === statuses[0])) {
    throw new Error("Підсумок перевірки файлів не узгоджується.");
  }
  return {failures, checked: checks.length};
}
if (typeof module !== "undefined") module.exports = {rasterReportSummary, rasterVerificationSummary};
if (typeof document !== "undefined") {
  const section = document.getElementById("diagnostic-report");
  const element = (tag, text) => { const node = document.createElement(tag); node.textContent = text; return node; };
  section.append(element("h2", "Перегляд звіту про сигнал"));
  section.append(element("p", "Виберіть збережений JSON-звіт. Файл читається у цьому браузері й не надсилається на сервер."));
  const label = element("label", "Звіт перевірки растра");
  const input = document.createElement("input"); input.type = "file"; input.accept = ".json,application/json"; input.id = "raster-report-file";
  label.append(input); section.append(label);
  const result = document.createElement("div"); result.id = "raster-report-summary"; result.setAttribute("role", "status"); result.setAttribute("aria-live", "polite"); section.append(result);
  let generation = 0;
  let reportDigest = null;
  const verificationLabel = element("label", "Результат перевірки контрольних сум (необов’язково)");
  const verificationInput = document.createElement("input"); verificationInput.type = "file"; verificationInput.accept = ".json,application/json"; verificationInput.id = "raster-verification-file"; verificationInput.disabled = true;
  verificationLabel.append(verificationInput); section.append(verificationLabel);
  const verificationResult = document.createElement("div"); verificationResult.id = "raster-verification-summary"; verificationResult.setAttribute("role", "status"); section.append(verificationResult);
  let verificationGeneration = 0;
  verificationInput.addEventListener("change", async () => {
    const current = ++verificationGeneration; const digest = reportDigest;
    verificationResult.replaceChildren();
    try {
      const file = verificationInput.files[0]; if (!file || !digest) return;
      if (file.size > 1048576) throw new Error("Перевірка перевищує 1 МБ.");
      const text = await file.text();
      if (current !== verificationGeneration || digest !== reportDigest) return;
      const summary = rasterVerificationSummary(JSON.parse(text), digest);
      verificationResult.append(element("p", summary.failures.length ? "Є змінені або відсутні файли: " + summary.failures.length : "У збереженій перевірці всі контрольні суми збіглися."));
      for (const item of summary.failures) verificationResult.append(element("p", item.path + " — " + item.result));
      verificationResult.append(element("p", "Це результат попередньої перевірки саме цього звіту. Поточні файли браузер не перевіряє; фізична точність не підтверджена."));
    } catch (error) {
      if (current === verificationGeneration) verificationResult.append(element("p", error.message));
    }
  });
  input.addEventListener("change", async () => {
    const current = ++generation; result.replaceChildren();
    reportDigest = null; verificationGeneration++; verificationInput.value = ""; verificationInput.disabled = true; verificationResult.replaceChildren();
    const file = input.files[0]; if (!file) return;
    try {
      if (file.size > 1048576) throw new Error("Звіт перевищує 1 МБ.");
      const bytes = await file.arrayBuffer(); if (generation !== current) return;
      const text = new TextDecoder("utf-8", {fatal: true}).decode(bytes);
      const summary = rasterReportSummary(JSON.parse(text));
      if (globalThis.crypto?.subtle) {
        const hash = await crypto.subtle.digest("SHA-256", bytes);
        if (generation !== current) return;
        reportDigest = Array.from(new Uint8Array(hash), value => value.toString(16).padStart(2, "0")).join("");
        verificationInput.disabled = false;
      }
      result.append(element("h3", summary.counts.inside_signal_nodata ? "Є відсутні дані всередині ділянки" : "Підсумок наявності сигналу"));
      const list = document.createElement("dl");
      for (const [label, key] of [["Пікселів усередині ділянки", "aoi_pixel_centres"], ["Із сигналом", "inside_signal_present"], ["Із нульовою амплітудою", "inside_zero_complex_amplitude"], ["Без даних", "inside_signal_nodata"]]) {
        list.append(element("dt", label), element("dd", summary.counts[key].toLocaleString("uk-UA")));
      }
      result.append(list, element("p", summary.gridVerified ? "Метадані географічних сіток узгоджені." : "Сітку задано вручну; відповідність заголовкам не перевірена."));
      result.append(element("p", "Це наявність сигналу, а не підтвердження точності чи деформацій. Перегляд JSON не перевіряє поточні файли растра; для цього потрібна повторна перевірка звіту."));
    } catch (error) {
      if (generation === current) result.append(element("p", "Не вдалося прочитати звіт: " + error.message));
    }
  });
}
