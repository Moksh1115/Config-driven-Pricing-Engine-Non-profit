"use strict";

// Zero duplicate pricing math in frontend: every financial figure, format, and
// comparison is computed strictly by the authoritative FastAPI Python backend.

const state = {
  page: "overview",
  apiKey: localStorage.getItem("ngo_api_key") || "dev-admin-key-change-me",
  actorId: localStorage.getItem("ngo_actor_id") || "admin-dashboard",
  theme: localStorage.getItem("ngo_theme") || "light",
};

document.documentElement.setAttribute("data-theme", state.theme);

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function api(path, options = {}) {
  const headers = {
    "Content-Type": "application/json",
    "X-API-Key": state.apiKey,
    "X-Actor-Id": state.actorId,
    ...(options.headers || {}),
  };
  const res = await fetch(path, { ...options, headers });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { raw: text };
  }
  if (!res.ok) {
    const msg = data?.error?.message || data?.detail || `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

function setBanner(html, type = "info") {
  const el = document.getElementById("global-alert");
  if (!html) {
    el.className = "hidden";
    el.innerHTML = "";
    return;
  }
  el.className = `alert alert-${type}`;
  el.innerHTML = html;
}

function toggleTheme() {
  state.theme = state.theme === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", state.theme);
  localStorage.setItem("ngo_theme", state.theme);
}

function switchPage(page) {
  state.page = page;
  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.page === page);
  });
  const titles = {
    overview: "Overview Dashboard",
    calculator: "Pricing Calculator (Recorded Quotation)",
    simulator: "Interactive Pricing Simulator",
    rules: "Pricing Rules Management",
    coupons: "Coupon Management",
    gst: "GST Configuration (Illustrative)",
    versions: "Configuration Versions & Rollback",
    audit: "Audit Logs",
    analytics: "Analytics & Reports",
    settings: "Settings & Access",
  };
  document.getElementById("page-title").textContent = titles[page] || page;
  document.getElementById("sidebar").classList.remove("open");
  setBanner("");
  renderPage(page);
}

async function renderPage(page) {
  const root = document.getElementById("view-root");
  root.innerHTML = `<div class="card empty">Loading ${escapeHtml(page)}...</div>`;
  try {
    if (page === "overview") await renderOverview(root);
    else if (page === "calculator") await renderCalculator(root, false);
    else if (page === "simulator") await renderCalculator(root, true);
    else if (page === "rules") await renderRules(root);
    else if (page === "coupons") await renderCoupons(root);
    else if (page === "gst") await renderGst(root);
    else if (page === "versions") await renderVersions(root);
    else if (page === "audit") await renderAudit(root);
    else if (page === "analytics") await renderAnalytics(root);
    else if (page === "settings") renderSettings(root);
  } catch (err) {
    root.innerHTML = `<div class="alert alert-error"><strong>Error:</strong> ${escapeHtml(err.message)}</div>`;
  }
}

async function renderOverview(root) {
  const [summary, audit, health] = await Promise.all([
    api("/api/v1/analytics/summary"),
    api("/api/v1/audit-logs?limit=6"),
    fetch("/health").then((r) => r.json()),
  ]);
  const [discFmt, gstFmt] = await Promise.all([
    api("/api/v1/locale/format", { method: "POST", body: JSON.stringify({ amount: summary.total_recorded_discounts }) }),
    api("/api/v1/locale/format", { method: "POST", body: JSON.stringify({ amount: summary.total_recorded_gst }) }),
  ]);
  document.getElementById("active-ver-badge").textContent = summary.current_config_version;
  document.getElementById("ist-clock").textContent = health.timestamp_ist;

  root.innerHTML = `
    <div class="alert alert-info">${escapeHtml(summary.data_note)}</div>
    <div class="grid-kpi">
      <div class="card"><div class="kpi-label">Recorded Calculations</div><div class="kpi-val">${summary.total_recorded_calculations}</div><div class="kpi-sub">Quotations only (excludes simulations)</div></div>
      <div class="card"><div class="kpi-label">Total Discounts Provided</div><div class="kpi-val">${escapeHtml(discFmt.currency)}</div><div class="kpi-sub">Compact: ${escapeHtml(discFmt.compact)}</div></div>
      <div class="card"><div class="kpi-label">Active Pricing Rules</div><div class="kpi-val">${summary.active_pricing_rules} / ${summary.total_pricing_rules}</div><div class="kpi-sub">Version: <span class="mono">${escapeHtml(summary.current_config_version)}</span></div></div>
      <div class="card"><div class="kpi-label">Active Coupons</div><div class="kpi-val">${summary.active_coupons} / ${summary.total_coupons}</div><div class="kpi-sub">Committed redemptions: ${summary.committed_coupon_redemptions}</div></div>
      <div class="card"><div class="kpi-label">Recorded GST (Illustrative)</div><div class="kpi-val">${escapeHtml(gstFmt.currency)}</div><div class="kpi-sub">Not statutory tax collected</div></div>
    </div>
    <div class="grid-2">
      <div class="card">
        <div class="card-title">Most Applied Rules</div>
        ${renderBarChart(summary.most_applied_rules.map((x) => ({ label: x.rule_id, value: x.count })))}
      </div>
      <div class="card">
        <div class="card-title">Recent Configuration & System Events</div>
        ${audit.items.length ? `<div class="table-wrap"><table><thead><tr><th>Time (IST)</th><th>Action</th><th>Entity</th><th>Actor</th></tr></thead><tbody>
          ${audit.items.map((a) => `<tr><td class="mono">${escapeHtml(a.timestamp.slice(0, 19).replace("T", " "))}</td><td><span class="badge badge-primary">${escapeHtml(a.action)}</span></td><td class="mono">${escapeHtml(a.entity_id)}</td><td>${escapeHtml(a.actor_id)}</td></tr>`).join("")}
        </tbody></table></div>` : `<div class="empty">No audit events recorded yet.</div>`}
      </div>
    </div>`;
}

function renderBarChart(items) {
  if (!items || !items.length) return `<div class="empty">No recorded quotation activity yet. Run a calculation in Pricing Calculator.</div>`;
  const max = Math.max(...items.map((i) => i.value), 1);
  return items.map((i) => {
    const pct = Math.max(4, Math.round((i.value / max) * 100));
    return `<div style="margin-bottom:10px;">
      <div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:3px;"><span class="mono">${escapeHtml(i.label)}</span><strong>${i.value}</strong></div>
      <div style="background:var(--surface-alt);border-radius:6px;height:10px;overflow:hidden;"><div style="width:${pct}%;background:var(--primary);height:100%;"></div></div>
    </div>`;
  }).join("");
}

async function renderCalculator(root, isSimulator) {
  const [active, versions] = await Promise.all([
    api("/api/v1/config/active"),
    api("/api/v1/versions?limit=50"),
  ]);
  const categories = active.config.category_tax_mappings.map((m) => m.category);
  const verOpts = versions.items
    .filter((v) => v.status !== "rejected")
    .map((v) => `<option value="${escapeHtml(v.version_id)}">${escapeHtml(v.version_id)} (${escapeHtml(v.status)})</option>`)
    .join("");

  root.innerHTML = `
    <div class="alert ${isSimulator ? "alert-warning" : "alert-info"}">
      ${isSimulator
        ? "<strong>Simulation Mode:</strong> Zero side effects. Does NOT consume coupons, alter rules, or record analytics."
        : "<strong>Quotation Mode:</strong> Calculates exact price via backend engine and records quotation analytics (still does NOT redeem coupons)."}
    </div>
    <div class="card">
      <div class="card-title">${isSimulator ? "Simulation Inputs" : "Order Inputs"}</div>
      <form id="calc-form">
        <div class="form-grid">
          <label>Product ID<input name="product_id" value="KIT-001" required></label>
          <label>Product Name<input name="product_name" value="Rural Education Kit" required></label>
          <label>Category<select name="product_category">${categories.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("")}</select></label>
          <label>Unit Price (INR exact string)<input name="unit_price" value="1000.00" required></label>
          <label>Quantity<input name="quantity" type="number" min="1" value="1" required></label>
          <label>Customer Type<select name="customer_type"><option>student</option><option>school</option><option>ngo_partner</option><option>community_center</option><option>general</option></select></label>
          <label>Order Date (YYYY-MM-DD / DD/MM/YYYY)<input name="order_date" value="2026-12-22" required></label>
          <label>Coupon Code (optional)<input name="coupon_code" placeholder="e.g., EDU50"></label>
          <label>Region (optional)<input name="region" placeholder="e.g., rural_maharashtra"></label>
          <label>Place of Supply (optional)<input name="place_of_supply" placeholder="e.g., MH or KA"></label>
          <label>Campaign ID (optional)<input name="campaign_id" placeholder="e.g., winter_2026"></label>
          <label class="checkbox-row"><input type="checkbox" name="rural_education_eligible" checked> Rural education eligible</label>
          <label class="checkbox-row"><input type="checkbox" name="tax_exempt"> Tax-exempt order</label>
          ${isSimulator ? `<label>Compare / Simulate Version<select name="version_id">${verOpts}</select></label>` : ""}
        </div>
        ${isSimulator ? `<label style="margin-bottom:12px;">Optional Draft Config JSON (for Active vs Draft Comparison)<textarea name="draft_json" rows="4" placeholder='Leave empty to simulate selected version, or paste JSON config to compare against active.'></textarea></label>` : ""}
        <div class="toolbar">
          <button class="btn btn-primary" type="submit">${isSimulator ? "Run Simulation" : "Calculate Price"}</button>
          ${isSimulator ? `<button class="btn" type="button" id="btn-compare">Compare vs Active</button>` : ""}
        </div>
      </form>
    </div>
    <div id="calc-output"></div>`;

  const getOrder = (form) => {
    const fd = new FormData(form);
    return {
      product_id: fd.get("product_id"),
      product_name: fd.get("product_name"),
      product_category: fd.get("product_category"),
      unit_price: String(fd.get("unit_price")).trim(),
      quantity: Number(fd.get("quantity")),
      customer_type: fd.get("customer_type"),
      rural_education_eligible: form.rural_education_eligible.checked,
      order_date: fd.get("order_date"),
      coupon_code: String(fd.get("coupon_code") || "").trim() || null,
      region: String(fd.get("region") || "").trim() || null,
      place_of_supply: String(fd.get("place_of_supply") || "").trim() || null,
      campaign_id: String(fd.get("campaign_id") || "").trim() || null,
      tax_exempt: form.tax_exempt.checked,
    };
  };

  document.getElementById("calc-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const out = document.getElementById("calc-output");
    out.innerHTML = `<div class="card empty">Calculating on authoritative backend...</div>`;
    try {
      const order = getOrder(e.target);
      let res;
      if (isSimulator) {
        const draftRaw = e.target.draft_json.value.trim();
        res = await api("/api/v1/pricing/simulate", {
          method: "POST",
          body: JSON.stringify({
            order,
            version_id: draftRaw ? null : e.target.version_id.value,
            draft_config: draftRaw ? JSON.parse(draftRaw) : null,
          }),
        });
      } else {
        res = await api("/api/v1/pricing/calculate", { method: "POST", body: JSON.stringify(order) });
      }
      out.innerHTML = renderBreakdownCard(res);
    } catch (err) {
      out.innerHTML = `<div class="alert alert-error">${escapeHtml(err.message)}</div>`;
    }
  });

  if (isSimulator) {
    document.getElementById("btn-compare").addEventListener("click", async () => {
      const form = document.getElementById("calc-form");
      const out = document.getElementById("calc-output");
      try {
        const draftRaw = form.draft_json.value.trim();
        const res = await api("/api/v1/pricing/compare", {
          method: "POST",
          body: JSON.stringify({
            order: getOrder(form),
            compare_version_id: draftRaw ? null : form.version_id.value,
            draft_config: draftRaw ? JSON.parse(draftRaw) : null,
          }),
        });
        out.innerHTML = `
          <div class="card">
            <div class="card-title">Comparison: <span class="mono">${escapeHtml(res.active_version)}</span> vs <span class="mono">${escapeHtml(res.compared_version)}</span></div>
            <div class="grid-kpi">
              <div class="card"><div class="kpi-label">Discount Difference</div><div class="kpi-val">${escapeHtml(res.difference.discount_diff_formatted)}</div></div>
              <div class="card"><div class="kpi-label">Taxable Difference</div><div class="kpi-val">${escapeHtml(res.difference.taxable_diff_formatted)}</div></div>
              <div class="card"><div class="kpi-label">Final Payable Difference</div><div class="kpi-val">${escapeHtml(res.difference.final_payable_diff_formatted)}</div></div>
            </div>
          </div>
          <div class="grid-2">${renderBreakdownCard(res.active, "Active Configuration")}${renderBreakdownCard(res.proposed, "Proposed / Draft Configuration")}</div>`;
      } catch (err) {
        out.innerHTML = `<div class="alert alert-error">${escapeHtml(err.message)}</div>`;
      }
    });
  }
}

function renderBreakdownCard(res, heading = "Pricing Breakdown") {
  const f = res.formatted || {};
  const gst = res.gst_breakdown || {};
  const cr = res.coupon_result;
  return `
    <div class="card">
      <div class="card-title">${escapeHtml(heading)} <span class="badge badge-muted mono">${escapeHtml(res.config_version)}</span></div>
      <div class="breakdown-row"><span>Original (${escapeHtml(res.quantity)} × ${escapeHtml(f.unit_price || res.original_unit_price)})</span><strong>${escapeHtml(f.subtotal || res.subtotal)}</strong></div>
      ${(res.applied_discounts || []).map((d) => `<div class="breakdown-row"><span>${escapeHtml(d.name)} (<span class="mono">${escapeHtml(d.rule_id)}</span>, prio ${d.priority})</span><strong style="color:var(--success)">-₹${escapeHtml(d.amount)}</strong></div>`).join("")}
      ${cr && cr.applied ? `<div class="breakdown-row"><span>Coupon <span class="mono">${escapeHtml(cr.coupon_code)}</span></span><strong style="color:var(--success)">-₹${escapeHtml(cr.amount)}</strong></div>` : ""}
      ${cr && !cr.applied ? `<div class="alert alert-warning" style="margin-top:8px;">Coupon skipped: ${escapeHtml(cr.reason)}</div>` : ""}
      <div class="breakdown-row"><span>Total Discount Savings</span><strong>${escapeHtml(f.total_discount_savings || res.total_discount_savings)}</strong></div>
      <div class="breakdown-row"><span>Taxable Amount</span><strong>${escapeHtml(f.taxable_amount || res.taxable_amount)}</strong></div>
      <div class="breakdown-row"><span>GST (${escapeHtml(gst.rate_percent)}%${gst.slab_id ? `, ${escapeHtml(gst.slab_id)}` : ""})</span><strong>${escapeHtml(f.gst_amount || gst.gst_amount)}</strong></div>
      ${gst.cgst_amount !== null && gst.cgst_amount !== undefined ? `<div class="breakdown-row" style="font-size:12px;color:var(--text-muted)"><span>CGST (${escapeHtml(gst.cgst_rate_percent)}%) / SGST (${escapeHtml(gst.sgst_rate_percent)}%)</span><span>₹${escapeHtml(gst.cgst_amount)} / ₹${escapeHtml(gst.sgst_amount)}</span></div>` : ""}
      ${gst.igst_amount !== null && gst.igst_amount !== undefined ? `<div class="breakdown-row" style="font-size:12px;color:var(--text-muted)"><span>IGST (${escapeHtml(gst.igst_rate_percent)}%)</span><span>₹${escapeHtml(gst.igst_amount)}</span></div>` : ""}
      <div class="breakdown-row total"><span>Final Payable Amount</span><span>${escapeHtml(f.final_payable_amount || res.final_payable_amount)}</span></div>
      <div class="kpi-sub" style="margin-top:8px;">ID: <span class="mono">${escapeHtml(res.calculation_id)}</span> | Date: ${escapeHtml(f.order_date || "")} | Compact: ${escapeHtml(f.final_payable_compact || "")}</div>
      <details style="margin-top:12px;"><summary style="cursor:pointer;font-size:13px;font-weight:600;">Evaluation Trace (${(res.evaluations || []).length} rules)</summary>
        <div class="table-wrap" style="margin-top:8px;"><table><thead><tr><th>Rule</th><th>Status</th><th>Reason</th></tr></thead><tbody>
          ${(res.evaluations || []).map((ev) => `<tr><td class="mono">${escapeHtml(ev.rule_id)}</td><td><span class="badge ${ev.applied ? "badge-success" : "badge-muted"}">${ev.applied ? "APPLIED" : "SKIPPED"}</span></td><td>${escapeHtml(ev.reason)}</td></tr>`).join("")}
        </tbody></table></div>
      </details>
    </div>`;
}

async function renderRules(root) {
  const [data, conflicts] = await Promise.all([api("/api/v1/rules"), api("/api/v1/config/conflicts")]);
  const findings = conflicts.conflict_report?.findings || [];
  root.innerHTML = `
    <div class="card">
      <div class="card-title">Pricing Rules (${data.total}) <span class="badge badge-primary mono">${escapeHtml(data.config_version)}</span></div>
      <div class="toolbar">
        <input id="rule-search" placeholder="Search rule ID or name..." style="min-width:240px;">
        <button class="btn" onclick="renderRules(document.getElementById('view-root'))">Refresh</button>
      </div>
      <div class="table-wrap"><table><thead><tr><th>ID / Name</th><th>Type</th><th>Value</th><th>Priority</th><th>Exclusivity</th><th>Status</th><th>Action</th></tr></thead><tbody id="rules-tbody">
        ${data.items.map((r) => `<tr>
          <td><div class="mono"><strong>${escapeHtml(r.rule_id)}</strong></div><div class="kpi-sub">${escapeHtml(r.name)}</div></td>
          <td>${escapeHtml(r.discount_type)} / ${escapeHtml(r.calculation_type)}</td>
          <td class="mono">${escapeHtml(r.value)}${r.calculation_type === "percentage" ? "%" : ""}</td>
          <td>${escapeHtml(r.priority)}</td>
          <td>${r.exclusive ? `<span class="badge badge-warning">Exclusive</span>` : r.exclusive_group ? `<span class="badge badge-primary">${escapeHtml(r.exclusive_group)}</span>` : `<span class="badge badge-muted">Stackable</span>`}</td>
          <td><span class="badge ${r.active ? "badge-success" : "badge-muted"}">${r.active ? "Active" : "Disabled"}</span></td>
          <td><button class="btn btn-sm" onclick="toggleRule('${escapeHtml(r.rule_id)}', ${!r.active})">${r.active ? "Disable" : "Enable"}</button></td>
        </tr>`).join("")}
      </tbody></table></div>
    </div>
    <div class="card">
      <div class="card-title">Conflict Detection Report (${findings.length} findings) <span class="badge ${conflicts.can_activate ? "badge-success" : "badge-error"}">${conflicts.can_activate ? "Can Activate" : "Blocked"}</span></div>
      ${findings.length ? `<div class="table-wrap"><table><thead><tr><th>ID</th><th>Severity</th><th>Rules</th><th>Explanation</th><th>Suggested Resolution</th></tr></thead><tbody>
        ${findings.map((f) => `<tr><td class="mono">${escapeHtml(f.conflict_id)}</td><td><span class="badge ${f.severity === "ERROR" ? "badge-error" : f.severity === "WARNING" ? "badge-warning" : "badge-primary"}">${escapeHtml(f.severity)}</span></td><td class="mono">${escapeHtml(f.affected_rules.join(", "))}</td><td>${escapeHtml(f.explanation)}</td><td>${escapeHtml(f.suggested_resolution)}</td></tr>`).join("")}
      </tbody></table></div>` : `<div class="empty">Zero conflicts detected in active configuration.</div>`}
    </div>`;
  document.getElementById("rule-search").addEventListener("input", (e) => {
    const q = e.target.value.toLowerCase();
    document.querySelectorAll("#rules-tbody tr").forEach((tr) => {
      tr.classList.toggle("hidden", !tr.textContent.toLowerCase().includes(q));
    });
  });
}

window.toggleRule = async function (ruleId, enable) {
  try {
    await api(`/api/v1/rules/${encodeURIComponent(ruleId)}/${enable ? "enable" : "disable"}`, { method: "POST" });
    setBanner(`Rule <strong>${escapeHtml(ruleId)}</strong> ${enable ? "enabled" : "disabled"} in a new active version.`, "success");
    await renderRules(document.getElementById("view-root"));
  } catch (err) {
    setBanner(escapeHtml(err.message), "error");
  }
};

async function renderCoupons(root) {
  const data = await api("/api/v1/coupons");
  root.innerHTML = `<div class="card">
    <div class="card-title">Coupon Catalog (${data.total}) <span class="badge badge-primary mono">${escapeHtml(data.config_version)}</span></div>
    <div class="table-wrap"><table><thead><tr><th>Code</th><th>Description</th><th>Discount</th><th>Min Order</th><th>Usage / Limit</th><th>Validity</th><th>Status</th></tr></thead><tbody>
      ${data.items.map((c) => `<tr>
        <td class="mono"><strong>${escapeHtml(c.coupon_code)}</strong></td>
        <td>${escapeHtml(c.description)}</td>
        <td class="mono">${escapeHtml(c.value)}${c.calculation_type === "percentage" ? "%" : ""} ${c.max_discount_amount ? `(max ₹${escapeHtml(c.max_discount_amount)})` : ""}</td>
        <td class="mono">₹${escapeHtml(c.min_order_amount)}</td>
        <td>${escapeHtml(c.total_uses || 0)} / ${c.max_uses ?? "∞"}</td>
        <td class="mono">${escapeHtml(c.start_date || "—")} → ${escapeHtml(c.expiry_date || "—")}</td>
        <td><span class="badge ${c.active ? "badge-success" : "badge-muted"}">${c.active ? "Active" : "Inactive"}</span></td>
      </tr>`).join("")}
    </tbody></table></div>
  </div>`;
}

async function renderGst(root) {
  const active = await api("/api/v1/config/active");
  const cfg = active.config;
  root.innerHTML = `
    <div class="alert alert-warning">${escapeHtml(cfg.metadata?.tax_disclaimer || "Illustrative demonstration GST rates only — not legal tax advice.")}</div>
    <div class="grid-2">
      <div class="card"><div class="card-title">GST Price Slabs [min, max)</div><div class="table-wrap"><table><thead><tr><th>Slab</th><th>Min (₹)</th><th>Max (₹)</th><th>Rate</th><th>Note</th></tr></thead><tbody>
        ${cfg.gst_slabs.map((s) => `<tr><td class="mono"><strong>${escapeHtml(s.slab_id)}</strong></td><td class="mono">${escapeHtml(s.min_amount)}</td><td class="mono">${s.max_amount ?? "∞"}</td><td>${escapeHtml(s.rate_percent)}%</td><td>${escapeHtml(s.description)}</td></tr>`).join("")}
      </tbody></table></div></div>
      <div class="card"><div class="card-title">Category Tax Mappings</div><div class="table-wrap"><table><thead><tr><th>Category</th><th>Mode</th><th>Fixed Rate</th><th>Description</th></tr></thead><tbody>
        ${cfg.category_tax_mappings.map((m) => `<tr><td class="mono"><strong>${escapeHtml(m.category)}</strong></td><td><span class="badge badge-primary">${escapeHtml(m.tax_mode)}</span></td><td>${m.fixed_rate_percent !== null ? `${escapeHtml(m.fixed_rate_percent)}%` : "—"}</td><td>${escapeHtml(m.description)}</td></tr>`).join("")}
      </tbody></table></div></div>
    </div>`;
}

async function renderVersions(root) {
  const data = await api("/api/v1/versions?limit=50");
  root.innerHTML = `
    <div class="card">
      <div class="card-title">Configuration Version History (${data.total})</div>
      <div class="table-wrap"><table><thead><tr><th>Version ID</th><th>Status</th><th>Schema</th><th>Created By</th><th>Summary</th><th>Actions</th></tr></thead><tbody>
        ${data.items.map((v) => `<tr>
          <td class="mono"><strong>${escapeHtml(v.version_id)}</strong><div class="kpi-sub">${escapeHtml(v.checksum.slice(0, 12))}...</div></td>
          <td><span class="badge ${v.status === "active" ? "badge-success" : v.status === "rejected" ? "badge-error" : "badge-muted"}">${escapeHtml(v.status)}</span></td>
          <td class="mono">${escapeHtml(v.schema_version)}</td>
          <td>${escapeHtml(v.created_by)}</td>
          <td>${escapeHtml(v.change_summary)}</td>
          <td>${v.status !== "active" && v.status !== "rejected" ? `<button class="btn btn-sm btn-primary" onclick="rollbackTo('${escapeHtml(v.version_id)}')">Rollback / Activate</button>` : "—"}</td>
        </tr>`).join("")}
      </tbody></table></div>
    </div>
    <div class="card">
      <div class="card-title">Import YAML / JSON Configuration</div>
      <textarea id="import-text" rows="6" placeholder="Paste JSON or YAML configuration here..."></textarea>
      <div class="toolbar" style="margin-top:10px;">
        <select id="import-fmt"><option value="auto">Auto-detect</option><option value="json">JSON</option><option value="yaml">YAML</option></select>
        <input id="import-summary" placeholder="Change summary" value="Dashboard import">
        <label class="checkbox-row" style="padding-top:0;"><input type="checkbox" id="import-activate"> Activate immediately</label>
        <button class="btn" onclick="validateImport()">Validate Only</button>
        <button class="btn btn-primary" onclick="submitImport()">Import Version</button>
      </div>
      <div id="import-result"></div>
    </div>`;
}

window.rollbackTo = async function (versionId) {
  try {
    await api(`/api/v1/versions/${encodeURIComponent(versionId)}/rollback`, {
      method: "POST",
      body: JSON.stringify({ reason: `Dashboard rollback to ${versionId}` }),
    });
    setBanner(`Successfully rolled back active configuration to <strong>${escapeHtml(versionId)}</strong>.`, "success");
    await renderVersions(document.getElementById("view-root"));
  } catch (err) {
    setBanner(escapeHtml(err.message), "error");
  }
};

window.validateImport = async function () {
  const out = document.getElementById("import-result");
  try {
    const res = await api("/api/v1/config/validate", {
      method: "POST",
      body: JSON.stringify({ content: document.getElementById("import-text").value, format: document.getElementById("import-fmt").value }),
    });
    out.innerHTML = `<pre class="json-box">${escapeHtml(JSON.stringify(res, null, 2))}</pre>`;
  } catch (err) {
    out.innerHTML = `<div class="alert alert-error">${escapeHtml(err.message)}</div>`;
  }
};

window.submitImport = async function () {
  const out = document.getElementById("import-result");
  try {
    const res = await api("/api/v1/config/import", {
      method: "POST",
      body: JSON.stringify({
        content: document.getElementById("import-text").value,
        format: document.getElementById("import-fmt").value,
        change_summary: document.getElementById("import-summary").value,
        activate: document.getElementById("import-activate").checked,
      }),
    });
    setBanner(`Imported version <strong>${escapeHtml(res.version_id)}</strong> (${escapeHtml(res.status)}).`, "success");
    await renderVersions(document.getElementById("view-root"));
  } catch (err) {
    out.innerHTML = `<div class="alert alert-error">${escapeHtml(err.message)}</div>`;
  }
};

async function renderAudit(root) {
  const data = await api("/api/v1/audit-logs?limit=50");
  root.innerHTML = `<div class="card">
    <div class="card-title">Append-Only Audit Logs (${data.total})</div>
    <div class="table-wrap"><table><thead><tr><th>Timestamp (IST)</th><th>Actor</th><th>Action</th><th>Entity</th><th>Version</th><th>Reason</th><th>Request ID</th></tr></thead><tbody>
      ${data.items.map((a) => `<tr>
        <td class="mono">${escapeHtml(a.timestamp.replace("T", " ").slice(0, 19))}</td>
        <td>${escapeHtml(a.actor_id)} <span class="badge badge-muted">${escapeHtml(a.actor_role)}</span></td>
        <td><span class="badge badge-primary">${escapeHtml(a.action)}</span></td>
        <td class="mono">${escapeHtml(a.entity_type)}:${escapeHtml(a.entity_id)}</td>
        <td class="mono">${escapeHtml(a.configuration_version)}</td>
        <td>${escapeHtml(a.change_reason)}</td>
        <td class="mono">${escapeHtml(a.request_id)}</td>
      </tr>`).join("")}
    </tbody></table></div>
  </div>`;
}

async function renderAnalytics(root) {
  const s = await api("/api/v1/analytics/summary");
  root.innerHTML = `
    <div class="alert alert-info">${escapeHtml(s.data_note)}</div>
    <div class="card">
      <div class="card-title">Analytics Summary <a class="btn btn-sm" href="/api/v1/analytics/export-csv" target="_blank">Export CSV</a></div>
      <div class="grid-kpi">
        <div class="card"><div class="kpi-label">Recorded Quotations</div><div class="kpi-val">${s.total_recorded_calculations}</div></div>
        <div class="card"><div class="kpi-label">Total Discounts</div><div class="kpi-val">₹${escapeHtml(s.total_recorded_discounts)}</div></div>
        <div class="card"><div class="kpi-label">Average Discount</div><div class="kpi-val">₹${escapeHtml(s.average_discount_amount)}</div></div>
        <div class="card"><div class="kpi-label">Committed Redemptions</div><div class="kpi-val">${s.committed_coupon_redemptions}</div></div>
      </div>
      <div class="grid-2">
        <div><h4 style="margin-bottom:10px;font-size:14px;">Most Applied Rules</h4>${renderBarChart(s.most_applied_rules.map((r) => ({ label: r.rule_id, value: r.count })))}</div>
        <div><h4 style="margin-bottom:10px;font-size:14px;">Calculations by Date</h4>${renderBarChart(s.calculations_by_date.map((d) => ({ label: d.date, value: d.count })))}</div>
      </div>
    </div>`;
}

function renderSettings(root) {
  root.innerHTML = `<div class="card">
    <div class="card-title">Dashboard API Credentials & Theme</div>
    <div class="alert alert-info">Local dev defaults: Admin = <span class="mono">dev-admin-key-change-me</span>, Viewer = <span class="mono">dev-viewer-key-change-me</span>. Configure via environment variables in production.</div>
    <div class="form-grid">
      <label>X-API-Key<input id="cfg-apikey" type="password" value="${escapeHtml(state.apiKey)}"></label>
      <label>X-Actor-Id<input id="cfg-actor" value="${escapeHtml(state.actorId)}"></label>
    </div>
    <div class="toolbar">
      <button class="btn btn-primary" onclick="saveSettings()">Save Settings</button>
      <button class="btn" onclick="toggleTheme()">Toggle Light / Dark Mode</button>
    </div>
  </div>`;
}

window.saveSettings = function () {
  state.apiKey = document.getElementById("cfg-apikey").value.trim();
  state.actorId = document.getElementById("cfg-actor").value.trim() || "admin-dashboard";
  localStorage.setItem("ngo_api_key", state.apiKey);
  localStorage.setItem("ngo_actor_id", state.actorId);
  setBanner("Settings saved locally.", "success");
};

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchPage(btn.dataset.page));
  });
  document.getElementById("theme-toggle").addEventListener("click", toggleTheme);
  document.getElementById("mobile-menu-btn").addEventListener("click", () => {
    document.getElementById("sidebar").classList.toggle("open");
  });
  switchPage("overview");
});
