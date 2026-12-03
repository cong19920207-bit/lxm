// 生活流后台页面公共辅助（STEP-030~036）

function lfEscapeHtml(text) {
  return String(text == null ? '' : text)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function lfPickValue(item) {
  if (!item) return null;
  if (item.has_draft) return item.draft;
  return item.active;
}

async function lfSaveDraft(configKey, configValue) {
  var res = await adminRequest('PUT', '/api/admin/life-config/draft', {
    config_key: configKey,
    config_value: configValue
  });
  if (res && res.code === 0) {
    showToast('草稿已保存', 'success');
    return true;
  }
  return false;
}

function lfPublishConfig(configKey, configValue, onDone) {
  showConfirmInput(
    '发布配置：' + configKey,
    '发布后将立即生效并开启 5 分钟监控窗口，请确认配置无误。',
    '确认发布',
    async function () {
      var res = await adminRequest('POST', '/api/admin/life-config/publish', {
        config_key: configKey,
        config_value: configValue,
        confirm_text: 'CONFIRM'
      });
      if (res && res.code === 0) {
        showToast('已发布，5 分钟监控窗口已开启', 'success');
        if (onDone) onDone();
      }
    }
  );
}

/** 初始化生活流页面：鉴权 + 侧栏 + 顶栏 + 只读模式隐藏编辑按钮 */
function initLifeFeedPage(activeKey, pageTitle, allowedRoles) {
  if (!checkAdminLogin()) return false;
  allowedRoles = allowedRoles || ['super_admin', 'ai_trainer'];
  if (allowedRoles.indexOf(getAdminRole()) < 0 &&
      !(LIFE_FEED_MENU[getAdminRole()] || []).some(function (m) { return m.key === activeKey; })) {
    window.location.href = '/admin/pages/error.html?type=403';
    return false;
  }
  document.getElementById('sidebar-mount').innerHTML = renderSidebar(activeKey);
  document.getElementById('header-mount').innerHTML = renderHeader(pageTitle);
  if (isLifeFeedReadOnly(activeKey)) {
    document.querySelectorAll('[data-edit-only]').forEach(function (el) {
      el.style.display = 'none';
    });
  }
  return true;
}

// 每个键由既有配置接口独立提交。网络结果不确定时，后续项留给操作者核实。
async function lfWriteItems(keys, valueOf, action, target, onSuccess) {
  var result = {}, stopped = false;
  var url = '/api/admin/life-config/' + (action === 'save' ? 'draft' : action === 'discard' ? 'discard' : 'publish');
  for (var key of keys) {
    if (stopped) { result[key] = '未执行'; continue; }
    var value = valueOf(key);
    if (value === null || (typeof value === 'number' && !Number.isFinite(value))) {
      result[key] = '失败，输入无效';
      continue;
    }
    var payload = {config_key:key};
    if (action !== 'discard') payload.config_value = value;
    if (action === 'publish') payload.confirm_text = 'CONFIRM';
    var method = action === 'save' ? 'PUT' : (action === 'discard' ? 'DELETE' : 'POST');
    var res = await adminRequest(method, action === 'discard' ? '/api/admin/life-config/draft/' + encodeURIComponent(key) : url, action === 'discard' ? null : payload, false,
      {returnErrorResponse:true, returnHttpStatus:true, returnAuthError:true, silentErrorToast:true});
    if (!res) { result[key] = '结果待核实，读取配置后可重试'; stopped = true; }
    else if (res.code !== 0) {
      result[key] = res.code === 403 ? '失败，无权限' : '失败，' + (res.message || res.detail || '请求未成功');
      if (action === 'publish' || res.code === 401 || res.code === 403) stopped = true;
    } else {
      result[key] = action === 'discard' && !res.data?.discarded ? '无可丢弃草稿' :
        {save:'草稿已保存，尚未发布',publish:'已发布',discard:'草稿已丢弃'}[action];
      if (onSuccess) onSuccess(key);
    }
  }
  target.textContent = Object.entries(result).map(function (pair) { return pair.join('　'); }).join('\n');
  return result;
}

function lfErrorText(res) {
  if (!res) return '读取失败，请重试';
  if (res.code === 403) return '无权限';
  if (typeof res.detail === 'string') return res.detail;
  return res.message || '操作失败，请检查输入并重试';
}
