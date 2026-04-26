/**
 * Approval webhook — Google Apps Script bound to the Orders Sheet.
 *
 * Deploy as: Web App, "Execute as: me", "Who has access: Anyone with the link".
 * Copy the deployed URL into config.yaml -> approval.webhook_url.
 *
 * Set Script Properties (File -> Project Settings -> Script Properties):
 *   APPROVAL_SIGNING_SECRET — same value as the Python APPROVAL_SIGNING_SECRET env var.
 *   PENDING_TAB             — "Pending"     (override only if your tabs are named differently)
 *   ORDERS_TAB              — "Orders"
 *   MANUAL_FIX_TAB          — "Manual Fix"
 *   AUDIT_LOG_TAB           — "Audit Log"
 *
 * Token format must match src/order_automation/approval.py:
 *   base64url(payload).base64url(hmac_sha256(secret, payload))
 *   payload = JSON {"action":"approve"|"reject", "exp": <unix>, "run_id": "<id>"}
 */

const PROPS = PropertiesService.getScriptProperties();

function doGet(e) {
  try {
    const token = (e && e.parameter && e.parameter.t) || '';
    if (!token) return _html('Missing token.', 400);

    const payload = _verifyToken(token);
    const sheet = SpreadsheetApp.getActiveSpreadsheet();
    const audit = _tab(sheet, 'AUDIT_LOG_TAB', 'Audit Log');
    const pending = _tab(sheet, 'PENDING_TAB', 'Pending');
    const orders = _tab(sheet, 'ORDERS_TAB', 'Orders');
    const manualFix = _tab(sheet, 'MANUAL_FIX_TAB', 'Manual Fix');

    if (_alreadyHandled(audit, payload.run_id)) {
      return _html(`Run <code>${_escape(payload.run_id)}</code> already processed. No change.`, 200);
    }

    if (payload.action === 'approve') {
      const moved = _moveRunRows(pending, orders, payload.run_id, /*decorate=*/true);
      _appendAudit(audit, payload.run_id, 'approved_via_webhook', moved, '', '', 'webhook approve');
      return _html(`Approved ${moved} rows for run <code>${_escape(payload.run_id)}</code>.`, 200);
    }
    if (payload.action === 'reject') {
      const moved = _moveRunRows(pending, manualFix, payload.run_id, /*decorate=*/false, 'rejected_via_webhook');
      _appendAudit(audit, payload.run_id, 'rejected_via_webhook', moved, '', '', 'webhook reject');
      return _html(`Rejected ${moved} rows for run <code>${_escape(payload.run_id)}</code>. Moved to Manual Fix.`, 200);
    }
    return _html('Unknown action.', 400);
  } catch (err) {
    console.error(err);
    return _html('Token error: ' + err.message, 400);
  }
}

function _verifyToken(token) {
  const secret = PROPS.getProperty('APPROVAL_SIGNING_SECRET');
  if (!secret) throw new Error('APPROVAL_SIGNING_SECRET not configured');
  const parts = token.split('.');
  if (parts.length !== 2) throw new Error('Malformed token');
  const body = _b64urlDecode(parts[0]);
  const sig = _b64urlDecode(parts[1]);
  const expected = Utilities.computeHmacSha256Signature(body, secret);
  if (!_constantTimeEquals(sig, expected)) throw new Error('Bad signature');
  const data = JSON.parse(_bytesToString(body));
  if (!data.action || !data.run_id || !data.exp) throw new Error('Missing fields');
  if (Math.floor(Date.now() / 1000) > Number(data.exp)) throw new Error('Token expired');
  if (data.action !== 'approve' && data.action !== 'reject') throw new Error('Bad action');
  return data;
}

function _alreadyHandled(audit, runId) {
  const data = audit.getDataRange().getValues();
  for (let i = 1; i < data.length; i++) {
    const row = data[i];
    if (row[1] === runId &&
        (row[2] === 'approved_via_webhook' || row[2] === 'rejected_via_webhook')) {
      return true;
    }
  }
  return false;
}

function _moveRunRows(srcTab, dstTab, runId, decorate, reason) {
  const data = srcTab.getDataRange().getValues();
  if (data.length < 2) return 0;
  const header = data[0];
  const moved = [];
  const indicesDesc = [];
  for (let i = 1; i < data.length; i++) {
    const row = data[i];
    if (row.indexOf(runId) !== -1) {
      moved.push(row);
      indicesDesc.push(i + 1); // sheet rows are 1-based
    }
  }
  if (moved.length === 0) return 0;

  const nowIso = new Date().toISOString();
  let toAppend;
  if (decorate) {
    // Pending -> Orders. Strip pending-only columns (confidence/band/flags/reasoning/source/run_id)
    // and add the orders-tab tail (source, run_id, approved_at_utc).
    const schemaLen = _schemaLength(srcTab);
    toAppend = moved.map((row) => {
      const schemaPart = row.slice(0, schemaLen);
      const confidence = row[schemaLen];
      const band = row[schemaLen + 1];
      return schemaPart.concat([
        'auto · ' + band + ' (' + confidence + ') · approved',
        runId,
        nowIso,
      ]);
    });
  } else {
    // Pending -> Manual Fix. Append moved_at_utc + reason after existing pending columns.
    toAppend = moved.map((row) => row.concat([nowIso, reason || 'rejected_via_webhook']));
  }
  dstTab.getRange(dstTab.getLastRow() + 1, 1, toAppend.length, toAppend[0].length).setValues(toAppend);
  // Delete from highest row to lowest so earlier deletes don't shift indices.
  indicesDesc.sort((a, b) => b - a).forEach((idx) => srcTab.deleteRow(idx));
  return moved.length;
}

function _schemaLength(srcTab) {
  // Pending headers are: <schema cols> + confidence,band,flags,reasoning,source_locator,run_id
  const headers = srcTab.getRange(1, 1, 1, srcTab.getLastColumn()).getValues()[0];
  const idx = headers.indexOf('confidence');
  if (idx < 0) throw new Error('Pending tab is missing the "confidence" header');
  return idx;
}

function _appendAudit(audit, runId, action, rowCount, emailMsgId, fileChecksum, notes) {
  audit.appendRow([new Date().toISOString(), runId, action, String(rowCount), emailMsgId || '', fileChecksum || '', notes || '']);
}

function _tab(sheet, propKey, fallback) {
  const name = PROPS.getProperty(propKey) || fallback;
  const tab = sheet.getSheetByName(name);
  if (!tab) throw new Error('Tab not found: ' + name);
  return tab;
}

function _html(msg, status) {
  return HtmlService.createHtmlOutput(
    '<html><body style="font-family:-apple-system,sans-serif;padding:24px;max-width:520px">' +
    '<h2>Order automation</h2><p>' + msg + '</p></body></html>'
  );
}

function _escape(s) {
  return String(s).replace(/[&<>"']/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}

function _b64urlDecode(s) {
  const pad = '='.repeat((4 - (s.length % 4)) % 4);
  return Utilities.base64DecodeWebSafe(s + pad);
}

function _bytesToString(bytes) {
  return Utilities.newBlob(bytes).getDataAsString('UTF-8');
}

function _constantTimeEquals(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}
