(function () {
  const config = window.__salesAgentConfig || {};
  const apiEndpoint = config.apiEndpoint;
  console.log('[SalesAgent] RAW config:', JSON.stringify(window.__salesAgentConfig));
  console.log('[SalesAgent] apiEndpoint:', apiEndpoint);
  if (!apiEndpoint) {
    console.error('[SalesAgent] apiEndpoint not configured — script will not load.');
    return;
  }

  // ── 注入样式 ──────────────────────────────────────────────────────
  const style = document.createElement('style');
  style.textContent = `
    /* ── Toast（smart_assistant_text / free_shipping / cart_payment_reminder） ── */
    .sa-toast {
      position: fixed;
      bottom: 24px;
      right: 24px;
      background: #ffffff;
      border-radius: 14px;
      padding: 18px 20px;
      box-shadow: 0 8px 32px rgba(0,0,0,0.18);
      border-left: 4px solid #6366f1;
      z-index: 999999;
      max-width: 320px;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
      animation: sa-slide-in 0.3s ease;
    }
    .sa-toast-title {
      font-size: 14px;
      font-weight: 700;
      color: #1e293b;
      margin-bottom: 6px;
    }
    .sa-toast-body {
      font-size: 13px;
      color: #475569;
      line-height: 1.5;
    }
    .sa-quick-replies {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-top: 10px;
    }
    .sa-quick-reply {
      padding: 5px 12px;
      border-radius: 20px;
      border: 1px solid #c7d2fe;
      background: #eef2ff;
      color: #4f46e5;
      font-size: 12px;
      cursor: pointer;
    }
    .sa-quick-reply:hover { background: #6366f1; color: white; }
    .sa-toast-close {
      position: absolute;
      top: 10px;
      right: 12px;
      background: none;
      border: none;
      font-size: 16px;
      color: #94a3b8;
      cursor: pointer;
      line-height: 1;
    }

    /* ── Modal backdrop（coupon / product_recommendation） ── */
    .sa-modal-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(0,0,0,0.5);
      z-index: 999998;
      display: flex;
      align-items: center;
      justify-content: center;
      animation: sa-fade-in 0.2s ease;
    }
    .sa-modal {
      background: white;
      border-radius: 16px;
      padding: 28px;
      max-width: 400px;
      width: 90%;
      box-shadow: 0 24px 64px rgba(0,0,0,0.2);
      position: relative;
      animation: sa-slide-in 0.25s ease;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    }
    .sa-modal-title {
      font-size: 20px;
      font-weight: 700;
      margin-bottom: 6px;
      color: #1e293b;
    }
    .sa-modal-reason {
      font-size: 13px;
      color: #64748b;
      margin-bottom: 16px;
      line-height: 1.5;
    }
    .sa-close {
      position: absolute;
      top: 14px;
      right: 14px;
      background: none;
      border: none;
      font-size: 18px;
      color: #94a3b8;
      cursor: pointer;
    }
    .sa-btn-primary {
      width: 100%;
      padding: 12px;
      border-radius: 8px;
      background: #6366f1;
      color: white;
      border: none;
      font-size: 14px;
      font-weight: 600;
      cursor: pointer;
      margin-top: 8px;
    }
    .sa-btn-primary:hover { background: #4f46e5; }
    .sa-btn-secondary {
      width: 100%;
      padding: 10px;
      border-radius: 8px;
      background: none;
      color: #94a3b8;
      border: 1px solid #e2e8f0;
      font-size: 13px;
      cursor: pointer;
      margin-top: 6px;
    }

    /* ── 优惠码 ── */
    .sa-code {
      background: #f8fafc;
      border: 2px dashed #6366f1;
      border-radius: 10px;
      padding: 14px;
      text-align: center;
      font-size: 26px;
      font-weight: 800;
      color: #6366f1;
      letter-spacing: 3px;
      font-family: monospace;
      margin: 12px 0;
      cursor: pointer;
      user-select: all;
    }
    .sa-code:hover { background: #eef2ff; }
    .sa-code-hint { font-size: 11px; color: #94a3b8; text-align: center; margin-bottom: 4px; }

    /* ── 倒计时 ── */
    .sa-countdown-wrap {
      background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
      border-radius: 14px;
      padding: 22px;
      text-align: center;
      margin-bottom: 16px;
    }
    .sa-countdown-label {
      font-size: 13px;
      color: rgba(255,255,255,0.85);
      margin-bottom: 10px;
    }
    .sa-countdown-timer {
      font-size: 42px;
      font-weight: 800;
      color: white;
      font-family: monospace;
      letter-spacing: 2px;
      line-height: 1;
    }
    .sa-countdown-sub {
      font-size: 12px;
      color: rgba(255,255,255,0.7);
      margin-top: 6px;
    }

    /* ── 商品推荐 ── */
    .sa-rec-list {
      display: flex;
      flex-direction: column;
      gap: 10px;
      margin: 12px 0;
    }
    .sa-rec-item {
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 10px 12px;
      border: 1px solid #e2e8f0;
      border-radius: 10px;
      background: #f8fafc;
    }
    .sa-rec-icon {
      width: 40px;
      height: 40px;
      border-radius: 8px;
      background: #e2e8f0;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 20px;
      flex-shrink: 0;
    }
    .sa-rec-name {
      font-size: 13px;
      font-weight: 600;
      color: #1e293b;
    }
    .sa-rec-id {
      font-size: 11px;
      color: #94a3b8;
      margin-top: 2px;
    }

    /* ── 包邮 ── */
    .sa-shipping-bar-track {
      background: #e2e8f0;
      border-radius: 999px;
      height: 8px;
      margin: 12px 0 6px;
      overflow: hidden;
    }
    .sa-shipping-bar-fill {
      height: 100%;
      border-radius: 999px;
      background: linear-gradient(90deg, #34d399, #059669);
      transition: width 0.6s ease;
    }
    .sa-shipping-labels {
      display: flex;
      justify-content: space-between;
      font-size: 11px;
      color: #64748b;
    }
    .sa-shipping-badge {
      display: inline-block;
      background: #d1fae5;
      color: #065f46;
      border-radius: 999px;
      padding: 4px 12px;
      font-size: 13px;
      font-weight: 700;
      margin: 8px 0;
    }

    /* ── 购物车提醒 ── */
    .sa-cart-total {
      background: #fef3c7;
      border-radius: 10px;
      padding: 12px 16px;
      margin: 12px 0;
      display: flex;
      align-items: center;
      justify-content: space-between;
    }
    .sa-cart-total-label { font-size: 13px; color: #92400e; }
    .sa-cart-total-amount {
      font-size: 22px;
      font-weight: 800;
      color: #b45309;
      font-family: monospace;
    }

    /* ── 反馈奖励 ── */
    .sa-survey-q {
      font-size: 14px;
      font-weight: 600;
      color: #1e293b;
      margin-bottom: 10px;
    }
    .sa-survey-options {
      display: flex;
      flex-direction: column;
      gap: 8px;
      margin-bottom: 14px;
    }
    .sa-survey-opt {
      padding: 10px 14px;
      border: 1px solid #e2e8f0;
      border-radius: 8px;
      font-size: 13px;
      cursor: pointer;
      background: white;
      color: #475569;
      text-align: left;
      transition: all 0.15s;
    }
    .sa-survey-opt:hover { border-color: #6366f1; color: #6366f1; background: #eef2ff; }
    .sa-survey-opt.selected { border-color: #6366f1; background: #6366f1; color: white; }
    .sa-survey-progress {
      font-size: 11px;
      color: #94a3b8;
      text-align: right;
      margin-bottom: 12px;
    }

    /* ── 动画 ── */
    @keyframes sa-slide-in {
      from { opacity: 0; transform: translateY(16px); }
      to   { opacity: 1; transform: translateY(0); }
    }
    @keyframes sa-fade-in {
      from { opacity: 0; }
      to   { opacity: 1; }
    }
  `;
  document.head.appendChild(style);

  // ── Session ───────────────────────────────────────────────────────
  function getCookie(name) {
    const m = document.cookie.match(new RegExp('(^|;)\\s*' + name + '=([^;]+)'));
    return m ? decodeURIComponent(m[2]) : null;
  }
  function makeId(p) {
    return p + Date.now() + '_' + Math.random().toString(36).slice(2, 9);
  }

  const visitorId = getCookie('_bt_visitor_id') || makeId('v_');
  const sessionId = sessionStorage.getItem('_bt_session') || makeId('sess_');
  sessionStorage.setItem('_bt_session', sessionId);
  const shop = config.shop || window.Shopify?.shop;

  // ── Action SSE 订阅 ───────────────────────────────────────────────
  let _actionES = null;
  let _actionReconnectTimer = null;

  function fetchMissedActions() {
    if (!shop) return;
    fetch(`${apiEndpoint}/api/events/actions/pending?shop=${encodeURIComponent(shop)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        const actions = data?.actions || [];
        for (const action of actions) {
          if (action?.action_type !== 'site_message') continue;
          handleAction({
            event: 'show_card',
            action_id: action.action_id,
            action_type: action.action_content?.message_type || 'site_message',
            parameters: action.action_content || {},
          });
        }
      })
      .catch((err) => console.warn('[SalesAgent] fetch missed actions failed', err));
  }

  function connectActionStream() {
    if (!shop || !visitorId) return;
    if (_actionES && _actionES.readyState !== EventSource.CLOSED) return;

    const url = `${apiEndpoint}/api/events/actions/stream?shop=${encodeURIComponent(shop)}&visitor_id=${encodeURIComponent(visitorId)}`;
    console.log('[SalesAgent] subscribing action SSE:', url);

    try {
      _actionES = new EventSource(url);
    } catch (err) {
      console.warn('[SalesAgent] EventSource init failed', err);
      _actionReconnectTimer = setTimeout(connectActionStream, 5000);
      return;
    }

    _actionES.onopen = () => {
      console.log('[SalesAgent] Action SSE connected');
      fetchMissedActions();
    };

    _actionES.onmessage = (evt) => {
      if (!evt?.data) return;
      try {
        const msg = JSON.parse(evt.data);
        if (msg) {
          console.log('[SalesAgent] action received:', msg);
          handleAction(msg);
        }
      } catch (e) {
        console.warn('[SalesAgent] SSE parse error:', e, evt.data);
      }
    };

    _actionES.onerror = (err) => {
      console.warn('[SalesAgent] Action SSE error, reconnect in 5s', err);
      try { _actionES.close(); } catch { /* noop */ }
      _actionES = null;
      _actionReconnectTimer = setTimeout(connectActionStream, 5000);
    };
  }

  // ── Action 路由 ───────────────────────────────────────────────────
  function handleAction(msg) {
    if (msg.event !== 'show_card') return;
    const { action_id, action_type, parameters: p } = msg;
    console.log('[SalesAgent] handleAction:', action_type, p);

    switch (action_type) {
      case 'coupon_card':             showCoupon(action_id, p); break;
      case 'product_recommendation':  showProductRec(action_id, p); break;
      case 'smart_assistant_text':    showAssistant(action_id, p); break;
      case 'countdown_timer':         showCountdown(action_id, p); break;
      case 'feedback_reward':         showFeedback(action_id, p); break;
      case 'free_shipping':           showFreeShipping(action_id, p); break;
      case 'cart_payment_reminder':   showCartReminder(action_id, p); break;
      default:
        console.warn('[SalesAgent] unknown action_type:', action_type);
    }
  }

  // ── Feedback ──────────────────────────────────────────────────────
  function feedback(actionId, type, detail) {
    fetch(`${apiEndpoint}/api/events/feedback`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'ngrok-skip-browser-warning': 'true',
      },
      body: JSON.stringify({
        uid: visitorId, session_id: sessionId,
        shop_id: shop, action_id: actionId,
        feedback_type: type, detail: detail || null
      })
    }).catch(() => {});
  }

  // ── 工具函数 ──────────────────────────────────────────────────────
  function removeAll(cls) {
    document.querySelectorAll('.' + cls).forEach(el => el.remove());
  }

  function copyToClipboard(text) {
    if (navigator?.clipboard?.writeText) {
      navigator.clipboard.writeText(text).catch(() => {});
    } else {
      const ta = document.createElement('textarea');
      ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.focus(); ta.select();
      try { document.execCommand('copy'); } catch {}
      document.body.removeChild(ta);
    }
  }

  // ── 1. 优惠券卡片 ─────────────────────────────────────────────────
  function showCoupon(actionId, p) {
    removeAll('sa-modal-backdrop');
    const code = p.discount_code || '';
    const backdrop = document.createElement('div');
    backdrop.className = 'sa-modal-backdrop';
    backdrop.innerHTML = `
      <div class="sa-modal">
        <button class="sa-close">✕</button>
        <div class="sa-modal-title">🎁 专属优惠券</div>
        <div class="sa-modal-reason">${esc(p.reason || '')}</div>
        <div class="sa-code-hint">点击复制优惠码</div>
        <div class="sa-code" title="点击复制">${esc(code)}</div>
        <button class="sa-btn-primary sa-accept">复制并去结账</button>
        <button class="sa-btn-secondary sa-dismiss">暂不需要</button>
      </div>
    `;
    backdrop.querySelector('.sa-code').addEventListener('click', () => {
      copyToClipboard(code);
      showCopyToast();
    });
    backdrop.querySelector('.sa-accept').addEventListener('click', () => {
      copyToClipboard(code);
      feedback(actionId, 'positive', `copied:${code}`);
      backdrop.remove();
      showCopyToast();
    });
    backdrop.querySelector('.sa-dismiss').addEventListener('click', () => {
      feedback(actionId, 'negative', 'dismissed');
      backdrop.remove();
    });
    backdrop.querySelector('.sa-close').addEventListener('click', () => {
      feedback(actionId, 'negative', 'closed');
      backdrop.remove();
    });
    document.body.appendChild(backdrop);
  }

  function showCopyToast() {
    const t = document.createElement('div');
    t.style.cssText = 'position:fixed;bottom:80px;right:24px;background:#1e293b;color:white;padding:10px 18px;border-radius:8px;font-size:13px;z-index:9999999;animation:sa-slide-in 0.25s ease;font-family:-apple-system,sans-serif;';
    t.textContent = '✅ 优惠码已复制！';
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 2000);
  }

  // ── 2. 商品推荐 ───────────────────────────────────────────────────
  function showProductRec(actionId, p) {
    removeAll('sa-modal-backdrop');
    const ids = p.product_ids || [];
    const itemsHtml = ids.map((id, i) => `
      <div class="sa-rec-item">
        <div class="sa-rec-icon">${['👟','👗','📱','🎧','💄'][i % 5]}</div>
        <div>
          <div class="sa-rec-name">推荐商品 ${i + 1}</div>
          <div class="sa-rec-id">${esc(id.replace('gid://shopify/Product/', 'ID: '))}</div>
        </div>
      </div>
    `).join('');

    const backdrop = document.createElement('div');
    backdrop.className = 'sa-modal-backdrop';
    backdrop.innerHTML = `
      <div class="sa-modal">
        <button class="sa-close">✕</button>
        <div class="sa-modal-title">✨ 猜你喜欢</div>
        <div class="sa-modal-reason">${esc(p.reason || '')}</div>
        <div class="sa-rec-list">${itemsHtml}</div>
        <button class="sa-btn-primary sa-accept">查看推荐商品</button>
        <button class="sa-btn-secondary sa-dismiss">暂不需要</button>
      </div>
    `;
    backdrop.querySelector('.sa-accept').addEventListener('click', () => {
      feedback(actionId, 'positive', 'view_recommendations');
      backdrop.remove();
    });
    backdrop.querySelector('.sa-dismiss').addEventListener('click', () => {
      feedback(actionId, 'negative', 'dismissed');
      backdrop.remove();
    });
    backdrop.querySelector('.sa-close').addEventListener('click', () => {
      feedback(actionId, 'negative', 'closed');
      backdrop.remove();
    });
    document.body.appendChild(backdrop);
  }

  // ── 3. 智能助手 Toast ─────────────────────────────────────────────
  function showAssistant(actionId, p) {
    removeAll('sa-toast');
    const replies = p.quick_replies || [];
    const el = document.createElement('div');
    el.className = 'sa-toast';
    el.innerHTML = `
      <button class="sa-toast-close">✕</button>
      <div class="sa-toast-title">💬 智能客服</div>
      <div class="sa-toast-body">${esc(p.content || '')}</div>
      ${replies.length ? `<div class="sa-quick-replies">
        ${replies.map(r => `<button class="sa-quick-reply">${esc(r)}</button>`).join('')}
      </div>` : ''}
    `;
    el.querySelector('.sa-toast-close').addEventListener('click', () => {
      feedback(actionId, 'negative', 'closed');
      el.remove();
    });
    el.querySelectorAll('.sa-quick-reply').forEach(btn => {
      btn.addEventListener('click', () => {
        feedback(actionId, 'positive', `reply:${btn.textContent}`);
        el.remove();
      });
    });
    document.body.appendChild(el);
    setTimeout(() => { if (el.parentNode) el.remove(); }, 30000);
  }

  // ── 4. 倒计时卡片 ─────────────────────────────────────────────────
  function showCountdown(actionId, p) {
    removeAll('sa-modal-backdrop');
    const minutes = p.duration_minutes ?? 15;
    let remainMicroSec = minutes * 60 * 1000;

    const backdrop = document.createElement('div');
    backdrop.className = 'sa-modal-backdrop';
    backdrop.innerHTML = `
      <div class="sa-modal">
        <button class="sa-close">✕</button>
        <div class="sa-countdown-wrap">
          <div class="sa-countdown-label">⏰ ${esc(p.content || '限时优惠')}</div>
          <div class="sa-countdown-timer" id="sa-cd-timer">--:--</div>
          <div class="sa-countdown-sub">倒计时结束后优惠失效</div>
        </div>
        <div class="sa-modal-reason">${esc(p.reason || '')}</div>
        <button class="sa-btn-primary sa-accept">立即抢购</button>
        <button class="sa-btn-secondary sa-dismiss">放弃优惠</button>
      </div>
    `;
    document.body.appendChild(backdrop);

    // 启动倒计时
    const timerEl = backdrop.querySelector('#sa-cd-timer');
    function tick() {
      if (!timerEl.parentNode) return;
      const m = Math.floor(remainMicroSec / 60000).toString().padStart(2, '0');
      const s = Math.floor((remainMicroSec % 60000) / 1000).toString().padStart(2, '0');
      const ms = Math.floor((remainMicroSec % 1000) / 10).toString().padStart(2, '0');
      timerEl.textContent = `${m}:${s}:${ms}`;
      if (remainMicroSec > 0) {
        remainMicroSec -= 10;
        setTimeout(tick, 1);
      } else {
        timerEl.textContent = '00:00';
        timerEl.style.color = '#f87171';
      }
    }
    tick();

    backdrop.querySelector('.sa-accept').addEventListener('click', () => {
      feedback(actionId, 'positive', 'clicked_cta');
      backdrop.remove();
    });
    backdrop.querySelector('.sa-dismiss').addEventListener('click', () => {
      feedback(actionId, 'negative', 'dismissed');
      backdrop.remove();
    });
    backdrop.querySelector('.sa-close').addEventListener('click', () => {
      feedback(actionId, 'negative', 'closed');
      backdrop.remove();
    });
  }

  // ── 5. 反馈奖励 ───────────────────────────────────────────────────
  function showFeedback(actionId, p) {
    removeAll('sa-modal-backdrop');
    const questions = p.survey_questions || ['您对本次购物体验满意吗？'];
    let currentQ = 0;
    const answers = [];

    const backdrop = document.createElement('div');
    backdrop.className = 'sa-modal-backdrop';
    document.body.appendChild(backdrop);

    function renderQ() {
      const q = questions[currentQ];
      const defaultOpts = ['非常满意 😊', '一般般 😐', '不太满意 😞'];
      backdrop.innerHTML = `
        <div class="sa-modal">
          <button class="sa-close">✕</button>
          <div class="sa-modal-title">🎁 分享您的想法</div>
          <div class="sa-survey-progress">${currentQ + 1} / ${questions.length}</div>
          <div class="sa-survey-q">${esc(q)}</div>
          <div class="sa-survey-options">
            ${defaultOpts.map(opt => `<button class="sa-survey-opt">${esc(opt)}</button>`).join('')}
          </div>
          ${currentQ < questions.length - 1
            ? ''
            : '<button class="sa-btn-primary sa-submit">提交并领取奖励 🎁</button>'
          }
          <button class="sa-btn-secondary sa-dismiss">跳过</button>
        </div>
      `;

      backdrop.querySelectorAll('.sa-survey-opt').forEach(btn => {
        btn.addEventListener('click', () => {
          backdrop.querySelectorAll('.sa-survey-opt').forEach(b => b.classList.remove('selected'));
          btn.classList.add('selected');
          answers[currentQ] = btn.textContent;

          setTimeout(() => {
            if (currentQ < questions.length - 1) {
              currentQ++;
              renderQ();
            }
          }, 300);
        });
      });

      const submitBtn = backdrop.querySelector('.sa-submit');
      if (submitBtn) {
        submitBtn.addEventListener('click', () => {
          feedback(actionId, 'positive', `survey:${JSON.stringify(answers)}`);
          backdrop.innerHTML = `
            <div class="sa-modal" style="text-align:center;padding:36px 28px;">
              <div style="font-size:48px;margin-bottom:12px;">🎉</div>
              <div class="sa-modal-title">感谢您的反馈！</div>
              <div class="sa-modal-reason">您的奖励已发放，请查收优惠码邮件。</div>
              <button class="sa-btn-primary sa-close-final">好的</button>
            </div>
          `;
          backdrop.querySelector('.sa-close-final').addEventListener('click', () => backdrop.remove());
        });
      }

      backdrop.querySelector('.sa-dismiss').addEventListener('click', () => {
        feedback(actionId, 'negative', 'skipped');
        backdrop.remove();
      });
      backdrop.querySelector('.sa-close').addEventListener('click', () => {
        feedback(actionId, 'negative', 'closed');
        backdrop.remove();
      });
    }

    renderQ();
  }

  // ── 6. 包邮提醒 Toast ─────────────────────────────────────────────
  function showFreeShipping(actionId, p) {
    removeAll('sa-toast');
    const threshold = p.threshold_amount ?? 99;
    const remaining = p.remaining_amount ?? 0;
    const progress = remaining > 0
      ? Math.round(((threshold - remaining) / threshold) * 100)
      : 100;
    const qualified = remaining <= 0;

    const el = document.createElement('div');
    el.className = 'sa-toast';
    el.style.borderLeftColor = '#34d399';
    el.innerHTML = `
      <button class="sa-toast-close">✕</button>
      <div class="sa-toast-title">🚚 免运费提醒</div>
      ${qualified
        ? `<div class="sa-shipping-badge">✅ 您已达到免运费门槛！</div>`
        : `<div class="sa-toast-body">${esc(p.reason || `再购 $${remaining.toFixed(2)} 即可免运费`)}</div>`
      }
      <div class="sa-shipping-bar-track">
        <div class="sa-shipping-bar-fill" style="width:${progress}%"></div>
      </div>
      <div class="sa-shipping-labels">
        <span>$0</span>
        <span style="color:#059669;font-weight:600">${qualified ? '🎉 已免运费' : `还差 $${remaining.toFixed(2)}`}</span>
        <span>$${threshold.toFixed(2)}</span>
      </div>
      <div class="sa-quick-replies" style="margin-top:10px;">
        <button class="sa-quick-reply" style="border-color:#bbf7d0;background:#f0fdf4;color:#065f46;">继续购物</button>
        <button class="sa-quick-reply" style="border-color:#bbf7d0;background:#f0fdf4;color:#065f46;">查看购物车</button>
      </div>
    `;
    el.querySelector('.sa-toast-close').addEventListener('click', () => {
      feedback(actionId, 'negative', 'closed');
      el.remove();
    });
    el.querySelectorAll('.sa-quick-reply').forEach(btn => {
      btn.addEventListener('click', () => {
        feedback(actionId, 'positive', `reply:${btn.textContent}`);
        el.remove();
      });
    });
    document.body.appendChild(el);
    setTimeout(() => { if (el.parentNode) el.remove(); }, 20000);
  }

  // ── 7. 购物车未付款提醒 ───────────────────────────────────────────
  function showCartReminder(actionId, p) {
    removeAll('sa-toast');
    const total = p.cart_total;
    const el = document.createElement('div');
    el.className = 'sa-toast';
    el.style.borderLeftColor = '#f59e0b';
    el.innerHTML = `
      <button class="sa-toast-close">✕</button>
      <div class="sa-toast-title">🛒 您的购物车在等您</div>
      ${total ? `
        <div class="sa-cart-total">
          <span class="sa-cart-total-label">购物车总计</span>
          <span class="sa-cart-total-amount">$${Number(total).toFixed(2)}</span>
        </div>
      ` : ''}
      <div class="sa-toast-body">${esc(p.reason || '您有未完成的订单，现在结账可享受专属优惠！')}</div>
      <div class="sa-quick-replies" style="margin-top:10px;">
        <button class="sa-quick-reply" style="border-color:#fde68a;background:#fffbeb;color:#92400e;">立即结账</button>
        <button class="sa-quick-reply" style="border-color:#fde68a;background:#fffbeb;color:#92400e;">查看购物车</button>
      </div>
    `;
    el.querySelector('.sa-toast-close').addEventListener('click', () => {
      feedback(actionId, 'negative', 'closed');
      el.remove();
    });
    el.querySelectorAll('.sa-quick-reply').forEach(btn => {
      btn.addEventListener('click', () => {
        feedback(actionId, 'positive', `reply:${btn.textContent}`);
        el.remove();
      });
    });
    document.body.appendChild(el);
    setTimeout(() => { if (el.parentNode) el.remove(); }, 25000);
  }

  // ── 工具：HTML 转义 ───────────────────────────────────────────────
  function esc(s) {
    if (s == null) return '';
    return String(s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  // ── Chat Widget ────────────────────────────────────────────────────
  class ChatWidget {
    constructor() {
      this.apiEndpoint = apiEndpoint;
      this.shop = shop;
      this.visitorId = visitorId;
      this.sessionId = sessionStorage.getItem('_bt_chat_session') || makeId('cs_');
      sessionStorage.setItem('_bt_chat_session', this.sessionId);
      this.messages = [];
      this.streaming = false;
      this.panel = null;
      this.messagesEl = null;
      this.inputEl = null;
      this.open = false;
      this.historyLoaded = false;
      this._historyCount = 0;
      this._historyTimer = null;
      this._seenHistoryIds = new Set();
      this._pendingLocal = [];
      this._cartId = sessionStorage.getItem('_bt_cart_id') || null;

      this._init();
    }

    _init() {
      // Floating button
      this.btn = document.createElement('div');
      this.btn.className = 'cw-fab';
      this.btn.innerHTML = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="2"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>';
      this.btn.addEventListener('click', () => this.toggle());
      document.body.appendChild(this.btn);

      // Panel
      this.panel = document.createElement('div');
      this.panel.className = 'cw-panel cw-hidden';
      this.panel.innerHTML = `
        <div class="cw-header">
          <span class="cw-header-title">💬 AI Assistant</span>
          <button class="cw-close">✕</button>
        </div>
        <div class="cw-messages"></div>
        <div class="cw-input-area">
          <input type="text" class="cw-input" placeholder="Type a message…" autocomplete="off" />
          <button class="cw-send" title="Send">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>
          </button>
        </div>
      `;
      document.body.appendChild(this.panel);

      this.messagesEl = this.panel.querySelector('.cw-messages');
      this.inputEl = this.panel.querySelector('.cw-input');

      this.panel.querySelector('.cw-close').addEventListener('click', () => this.close());
      this.panel.querySelector('.cw-send').addEventListener('click', () => this._send());
      this.inputEl.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); this._send(); }
      });

      // Event delegation for product card interactions
      this.messagesEl.addEventListener('click', (e) => {
        const btn = e.target.closest('.cw-qty-minus');
        if (btn) { const inp = btn.parentElement.querySelector('.cw-qty-input'); inp.value = Math.max(1, (parseInt(inp.value) || 1) - 1); return; }
        const plus = e.target.closest('.cw-qty-plus');
        if (plus) { const inp = plus.parentElement.querySelector('.cw-qty-input'); inp.value = Math.min(99, (parseInt(inp.value) || 1) + 1); return; }
        const addBtn = e.target.closest('.cw-add-btn');
        if (addBtn && !addBtn.disabled) { this._handleAddToCart(addBtn); }
      });
      this.messagesEl.addEventListener('change', (e) => {
        if (e.target.classList.contains('cw-variant-select') && e.target.tagName === 'SELECT') {
          const card = e.target.closest('.cw-product-card');
          if (!card) return;
          const variantId = e.target.value;
          const btn = card.querySelector('.cw-add-btn');
          btn.disabled = !variantId;
          btn.dataset.variantId = variantId;
          // Update price display
          const priceEl = card.querySelector('.cw-product-price');
          const selected = e.target.options[e.target.selectedIndex];
          if (variantId && priceEl) {
            const match = selected?.text?.match(/- ([\d.]+)/);
            if (match) priceEl.textContent = (priceEl.dataset.currency || 'USD') + ' ' + match[1];
          }
        }
      });
    }

    toggle() {
      this.open ? this.close() : this.openPanel();
    }

    openPanel() {
      this.open = true;
      this.panel.classList.remove('cw-hidden');
      this.btn.classList.add('cw-fab-active');
      if (!this.historyLoaded) {
        this._loadHistory();
        this.historyLoaded = true;
      }
      if (this._historyTimer) clearInterval(this._historyTimer);
      this._historyTimer = setInterval(() => this._loadHistory(), 3000);
      setTimeout(() => this.inputEl.focus(), 100);
    }

    close() {
      this.open = false;
      this.panel.classList.add('cw-hidden');
      this.btn.classList.remove('cw-fab-active');
      if (this._historyTimer) {
        clearInterval(this._historyTimer);
        this._historyTimer = null;
      }
    }

    _appendMessage(role, content, extra) {
      const div = document.createElement('div');
      div.className = `cw-msg cw-msg-${role}`;
      if (extra?.type === 'product_cards' || extra?.type === 'add_to_cart') {
        const cards = extra.type === 'add_to_cart' ? [extra.card] : extra.cards;
        const cardsHtml = cards.map(c => this._renderProductCard(c, extra)).join('');
        div.innerHTML = cardsHtml;
      } else if (extra?.type === 'handoff') {
        div.innerHTML = `<div class="cw-system-msg">↔️ ${esc(extra.from)} → ${esc(extra.to)}</div>`;
      } else if (extra?.type === 'tool_call') {
        div.innerHTML = `<div class="cw-system-msg">🔍 ${esc(extra.tool)}…</div>`;
      } else if (extra?.type === 'approval') {
        div.innerHTML = `
          <div class="cw-approval">
            <div class="cw-approval-text">${esc(content)}</div>
            <div class="cw-approval-btns">
              <button class="cw-approve-yes" data-aid="${esc(extra.approval_id)}">✅ Confirm</button>
              <button class="cw-approve-no" data-aid="${esc(extra.approval_id)}">❌ Cancel</button>
            </div>
          </div>
        `;
      } else {
        div.innerHTML = `<div class="cw-bubble">${this._renderMarkdown(content)}</div>`;
      }
      this.messagesEl.appendChild(div);
      this._scrollBottom();
      this.messages.push({ role, content, extra });
      return div;
    }

    _appendStreamingMsg() {
      const div = document.createElement('div');
      div.className = 'cw-msg cw-msg-assistant';
      div.innerHTML = '<div class="cw-bubble"></div>';
      this.messagesEl.appendChild(div);
      this._scrollBottom();
      return div.querySelector('.cw-bubble');
    }

    _scrollBottom() {
      requestAnimationFrame(() => {
        this.messagesEl.scrollTop = this.messagesEl.scrollHeight;
      });
    }

    _renderMarkdown(text) {
      if (typeof marked !== 'undefined') {
        return marked.parse(text || '', { breaks: true, gfm: true });
      }
      // Fallback if CDN failed to load
      return esc(text || '')
        .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
        .replace(/\n/g, '<br>');
    }

    _renderProductCard(card, extra) {
      const variants = card.variants || [];
      const hasMultiple = variants.length > 1;
      const preselected = extra?.selected_variant_id || null;
      const productUrl = card.handle ? `https://${this.shop}/products/${card.handle}` : '#';

      // Build variant <option> list
      const variantOptions = variants.map(v => {
        const stock = v.in_stock === false ? ' ❌' : ' ✅';
        const label = `${v.title || 'Default'} - ${v.price || ''}${v.in_stock === false ? ' (Out of stock)' : ''}`;
        return `<option value="${esc(v.variant_id)}" ${v.in_stock === false ? 'disabled' : ''} ${preselected === v.variant_id ? 'selected' : ''}>${esc(label)}</option>`;
      }).join('');

      // Default price: preselected variant, or first in-stock, or first
      const defaultVariant = preselected
        ? variants.find(v => v.variant_id === preselected)
        : variants.find(v => v.in_stock !== false) || variants[0];

      return `
        <div class="cw-product-card" data-product-id="${esc(card.product_id)}" data-shop="${esc(this.shop)}" data-session="${esc(this.sessionId)}">
          <a class="cw-card-img-link" href="${esc(productUrl)}" target="_blank" rel="noopener">
            ${card.image_url ? `<img class="cw-product-img" src="${esc(card.image_url)}" alt="${esc(card.title)}" />` : '<div class="cw-product-img cw-product-img-placeholder">📦</div>'}
          </a>
          <div class="cw-product-info">
            <a class="cw-product-title" href="${esc(productUrl)}" target="_blank" rel="noopener">${esc(card.title)}</a>
            ${card.vendor ? `<div class="cw-product-vendor">${esc(card.vendor)}</div>` : ''}
            <div class="cw-product-price" data-currency="${esc(card.currency || 'USD')}">${esc(card.currency || 'USD')} ${esc(defaultVariant?.price || '')}</div>
            ${hasMultiple ? `
              <select class="cw-variant-select">
                <option value="">Select variant…</option>
                ${variantOptions}
              </select>
            ` : variants.length === 1 ? `
              <input type="hidden" class="cw-variant-select" value="${esc(variants[0]?.variant_id || '')}" />
            ` : ''}
            <div class="cw-product-actions">
              <div class="cw-qty-control">
                <button class="cw-qty-btn cw-qty-minus" type="button">−</button>
                <input type="number" class="cw-qty-input" value="1" min="1" max="99" />
                <button class="cw-qty-btn cw-qty-plus" type="button">+</button>
              </div>
              <button class="cw-add-btn" ${hasMultiple && !preselected ? 'disabled' : ''} data-variant-id="${esc(preselected || (hasMultiple ? '' : (variants[0]?.variant_id || '')))}">
                Add to Cart
              </button>
            </div>
            <div class="cw-cart-result" style="display:none"></div>
          </div>
        </div>
      `;
    }

    _historyMessage(role, content, agentName) {
      if (role === 'user') return { role: 'user', content };
      if (role === 'assistant') return { role: 'assistant', content };
      if (role === 'message') {
        try {
          const parsed = JSON.parse(content);
          return { role: 'assistant', content: parsed.text || content };
        } catch {
          return { role: 'assistant', content };
        }
      }
      if (role === 'tool_call' || role === 'tool_result' || role === 'human_handoff') return null;
      return { role, content };
    }

    async _loadHistory() {
      try {
        const res = await fetch(`${this.apiEndpoint}/api/chat/history?session_id=${encodeURIComponent(this.sessionId)}&shop_name=${encodeURIComponent(this.shop)}`, {
          headers: { 'ngrok-skip-browser-warning': 'true' },
        });
        if (!res.ok) return;
        const data = await res.json();
        if (data.messages?.length > this._historyCount) {
          const fresh = data.messages.slice(this._historyCount);
          for (const msg of fresh) {
            if (msg.id && this._seenHistoryIds.has(msg.id)) continue;
            const normalized = this._historyMessage(msg.role, msg.content, msg.agent_name);
            if (normalized) {
              const localIdx = this._pendingLocal.findIndex(
                (p) => p.role === normalized.role && p.content === normalized.content
              );
              if (localIdx !== -1) {
                this._pendingLocal.splice(localIdx, 1);
              } else {
                this._appendMessage(normalized.role, normalized.content);
              }
            }
            if (msg.id) this._seenHistoryIds.add(msg.id);
          }
          this._historyCount = data.messages.length;
        }
      } catch (e) {
        console.warn('[ChatWidget] history load failed:', e);
      }
    }

    async _send() {
      const text = this.inputEl.value.trim();
      if (!text || this.streaming) return;
      this.inputEl.value = '';

      this._pendingLocal.push({ role: 'user', content: text });
      this._appendMessage('user', text);

      this.streaming = true;
      this.inputEl.disabled = true;

      try {
        const res = await fetch(`${this.apiEndpoint}/api/chat`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            message: text,
            session_id: this.sessionId,
            shop_name: this.shop,
            customer_id: this.visitorId,
          }),
        });

        if (!res.ok) {
          this._appendMessage('assistant', 'Sorry, something went wrong. Please try again.');
          return;
        }

        const bubble = this._appendStreamingMsg();
        let fullText = '';

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;

          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split('\n');
          buffer = lines.pop() || '';

          for (const line of lines) {
            if (line.startsWith('event: ')) {
              this._currentSseEvent = line.slice(7).trim();
            } else if (line.startsWith('data: ')) {
              try {
                const data = JSON.parse(line.slice(6));
                this._handleSseEvent(data, bubble, (t) => { fullText = t; });
              } catch {}
            }
          }
        }

        // Process any remaining buffer
        if (buffer.startsWith('data: ')) {
          try {
            const data = JSON.parse(buffer.slice(6));
            this._handleSseEvent(data, bubble, (t) => { fullText = t; });
          } catch {}
        }

        // Finalize the streaming bubble
        bubble.innerHTML = this._renderMarkdown(fullText);
        if (fullText) {
          this._pendingLocal.push({ role: 'assistant', content: fullText });
        }
      } catch (e) {
        console.error('[ChatWidget] send error:', e);
        this._appendMessage('assistant', 'Network error. Please try again.');
      } finally {
        this.streaming = false;
        this.inputEl.disabled = false;
        this.inputEl.focus();
      }
    }

    _handleSseEvent(data, bubble, setFullText) {
      const eventType = this._currentSseEvent;

      switch (eventType) {
        case 'text':
          // Streaming token — real-time markdown rendering
          // setFullText is (t) => { fullText = t }, but we need read+write,
          // so we track via a data attribute on the bubble
          const prev = bubble.dataset.fullText || '';
          const next = prev + (data.token || '');
          bubble.dataset.fullText = next;
          setFullText(next);
          bubble.innerHTML = this._renderMarkdown(next);
          this._scrollBottom();
          break;

        case 'message':
          // Complete message — overwrite streaming text
          bubble.dataset.fullText = data.text || '';
          bubble.innerHTML = this._renderMarkdown(data.text || '');
          setFullText(data.text || '');
          this._scrollBottom();
          break;

        case 'product_cards':
          if (data.cards?.length) {
            this._appendMessage('assistant', '', { type: 'product_cards', cards: data.cards });
          }
          break;

        case 'add_to_cart':
          if (Array.isArray(data)) {
            for (const item of data) {
              if (!item.product_card) continue;
              this._appendMessage('assistant', '', {
                type: 'add_to_cart',
                card: item.product_card,
                selected_variant_id: item.selected_variant_id,
                quantity: item.quantity,
              });
              // Auto-add if variant is pre-selected
              if (item.selected_variant_id) {
                setTimeout(() => {
                  const card = this.messagesEl.querySelector(`.cw-product-card[data-product-id="${item.product_card.product_id}"]`);
                  const btn = card?.querySelector('.cw-add-btn');
                  if (btn && !btn.disabled) this._handleAddToCart(btn);
                }, 100);
              }
            }
          }
          break;

        case 'handoff':
          this._appendMessage('system', '', { type: 'handoff', from: data.from, to: data.to });
          break;

        case 'tool_call':
          this._appendMessage('system', '', { type: 'tool_call', tool: data.tool });
          break;

        case 'approval_required':
          this._appendMessage('system', `Confirm: ${data.tool}`, {
            type: 'approval',
            approval_id: data.approval_id,
          });
          // Wire up approval buttons
          setTimeout(() => {
            this.panel.querySelectorAll('.cw-approve-yes').forEach(btn => {
              if (!btn.dataset.bound) {
                btn.dataset.bound = '1';
                btn.addEventListener('click', () => this._handleApproval(btn.dataset.aid, 'approve'));
              }
            });
            this.panel.querySelectorAll('.cw-approve-no').forEach(btn => {
              if (!btn.dataset.bound) {
                btn.dataset.bound = '1';
                btn.addEventListener('click', () => this._handleApproval(btn.dataset.aid, 'reject'));
              }
            });
          }, 50);
          break;

        case 'done':
          // Stream complete
          break;

        case 'error':
          this._appendMessage('assistant', `Error: ${data.message || 'Unknown error'}`);
          break;
      }
    }

    async _handleApproval(approvalId, decision) {
      try {
        await fetch(`${this.apiEndpoint}/api/chat/approve`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            approval_id: approvalId,
            session_id: this.sessionId,
            shop_name: this.shop,
            decision,
          }),
        });
      } catch (e) {
        console.error('[ChatWidget] approval error:', e);
      }
    }

    async _handleAddToCart(btn) {
      const card = btn.closest('.cw-product-card');
      if (!card) return;

      const variantId = btn.dataset.variantId;
      if (!variantId) return;

      const qtyInput = card.querySelector('.cw-qty-input');
      const quantity = parseInt(qtyInput?.value) || 1;
      const resultEl = card.querySelector('.cw-cart-result');

      btn.disabled = true;
      btn.textContent = 'Adding…';
      btn.classList.add('loading');
      resultEl.style.display = 'none';

      try {
        const res = await fetch(`${this.apiEndpoint}/api/chat/cart`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            shop_name: this.shop,
            session_id: this.sessionId,
            variant_id: variantId,
            quantity,
            cart_id: this._cartId || undefined,
          }),
        });

        const data = await res.json();
        if (!res.ok || data.error) {
          throw new Error(data.error || data.detail || `HTTP ${res.status}`);
        }

        // Persist cart_id for subsequent adds
        if (data.cart_id) {
          this._cartId = data.cart_id;
          sessionStorage.setItem('_bt_cart_id', data.cart_id);
        }

        // Sync cart state back to agent context
        try {
          await fetch(`${this.apiEndpoint}/api/chat/sync-cart`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              shop_name: this.shop,
              session_id: this.sessionId,
              cart_id: data.cart_id || this._cartId,
              cart_items: data.lines || [],
              variant_id: variantId,
            }),
          });
        } catch (syncErr) {
          console.warn('[ChatWidget] sync-cart failed:', syncErr);
        }

        // Show success
        btn.textContent = '✓ Added';
        btn.classList.remove('loading');
        btn.classList.add('added');
        resultEl.innerHTML = data.checkout_url
          ? `<a class="cw-checkout-link" href="${esc(data.checkout_url)}" target="_blank" rel="noopener">View Cart / Checkout →</a>`
          : 'Added to cart!';
        resultEl.style.display = 'block';

        // Re-enable button after a delay
        setTimeout(() => {
          btn.disabled = false;
          btn.textContent = 'Add to Cart';
          btn.classList.remove('added');
        }, 2000);

      } catch (e) {
        console.error('[ChatWidget] add-to-cart error:', e);
        btn.disabled = false;
        btn.textContent = 'Add to Cart';
        btn.classList.remove('loading');
        resultEl.innerHTML = `<span class="cw-cart-error">Failed: ${esc(e.message)}</span>`;
        resultEl.style.display = 'block';
      }
    }
  }

  // ── 启动 ──────────────────────────────────────────────────────────
  console.log('[SalesAgent] starting for:', shop, visitorId);
  connectActionStream();

  // Init chat widget (if enabled in settings)
  if (config.chat_enabled !== false) {
    new ChatWidget();
  }
})();
