// ==UserScript==
// @name         抖音批量收藏助手 (v0.7 - Full Stack Bridge)
// @namespace    http://tampermonkey.net/
// @version      0.7
// @description  前端选卡 + Python本地后端队列/节奏/落盘 + 页面fetch收藏
// @author       You
// @match        https://www.douyin.com/*
// @grant        none
// ==/UserScript==

(function () {
    'use strict';

    const COLLECT_API = 'https://www.douyin.com/aweme/v1/web/aweme/collect/';
    const BRIDGE_API = 'http://127.0.0.1:8765';
    const VIDEO_ID_RE = /\/video\/(\d+)/;
    const BASE_DELAY_MS = 500;
    const JITTER_MS = 300;
    const POISSON_MEAN_EXTRA_MS = 260;
    const RATE_LIMIT_CODES = new Set([2154, 4000, 2101]);

    let isSelectMode = false;
    let isCollecting = false;
    let isDragging = false;
    let startX, startY;
    let selectionBox = null;

    function createControlPanel() {
        if (document.getElementById('dy-helper-panel')) return;

        const panel = document.createElement('div');
        panel.id = 'dy-helper-panel';
        panel.style.cssText = `
            position: fixed; top: 150px; left: 30px; background: #161823; color: white;
            padding: 15px; border-radius: 12px; z-index: 999999;
            box-shadow: 0 4px 20px rgba(0,0,0,0.5); border: 1px solid #2f303a;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; width: 230px;
        `;

        panel.innerHTML = `
            <h3 style="margin: 0 0 12px 0; font-size: 14px; text-align: center; color: #fe2c55;">批量助手 v0.7</h3>
            <button id="btn-toggle-select" style="width: 100%; margin-bottom: 8px; padding: 7px; cursor: pointer; background: #2f303a; color: white; border: none; border-radius: 6px;">开启批量选择</button>
            <button id="btn-execute" style="width: 100%; padding: 7px; cursor: pointer; background: #fe2c55; color: white; border: none; border-radius: 6px; font-weight: bold; display: none;">执行批量收藏 (0)</button>
            <button id="btn-clear" style="width: 100%; margin-top: 6px; padding: 6px; cursor: pointer; background: #2f303a; color: #aaa; border: none; border-radius: 6px; display: none; font-size: 11px;">清除所有选择</button>
            <div id="status-msg" style="margin-top: 10px; font-size: 12px; color: #aaa; text-align: center; line-height: 1.45;">状态：等待操作<br>(先运行 python douyin_to_collect.py --server)</div>
            <div id="result-list" style="display:none; margin-top: 10px; max-height: 220px; overflow:auto; font-size: 11px; line-height: 1.45;"></div>
        `;
        document.body.appendChild(panel);

        document.getElementById('btn-toggle-select').addEventListener('click', toggleSelectionMode);
        document.getElementById('btn-execute').addEventListener('click', executeBatchCollect);
        document.getElementById('btn-clear').addEventListener('click', clearSelection);
    }

    function updateCounter() {
        const total = getSelectedCards().length;
        const exeBtn = document.getElementById('btn-execute');
        if (exeBtn) exeBtn.textContent = `执行批量收藏 (${total})`;
    }

    function setStatus(html) {
        const msg = document.getElementById('status-msg');
        if (msg) msg.innerHTML = html;
    }

    function toggleSelectionMode() {
        if (isCollecting) return;
        const btn = document.getElementById('btn-toggle-select');
        const exeBtn = document.getElementById('btn-execute');
        const clearBtn = document.getElementById('btn-clear');

        isSelectMode = !isSelectMode;

        if (isSelectMode) {
            btn.innerText = '关闭批量选择';
            btn.style.background = '#404254';
            exeBtn.style.display = 'block';
            clearBtn.style.display = 'block';
            setStatus('状态：已激活<br><b>Python Bridge + 页面 fetch</b>');
            generateCheckboxes();
            document.body.style.userSelect = 'none';
        } else {
            btn.innerText = '开启批量选择';
            btn.style.background = '#2f303a';
            exeBtn.style.display = 'none';
            clearBtn.style.display = 'none';
            setStatus('状态：等待操作<br>(先运行 python douyin_to_collect.py --server)');
            document.querySelectorAll('.helper-checkbox-wrapper').forEach(el => el.remove());
            document.body.style.userSelect = '';
            hideResultList();
        }
        updateCounter();
    }

    function generateCheckboxes() {
        document.querySelectorAll('a[href*="/video/"]').forEach(card => {
            const videoId = extractVideoId(card.href || card.getAttribute('href'));
            if (!videoId) return;

            const rect = card.getBoundingClientRect();
            if (rect.width < 80 || rect.height < 80) return;
            if (card.querySelector('.helper-checkbox-wrapper')) return;

            if (window.getComputedStyle(card).position === 'static') card.style.position = 'relative';
            card.dataset.dyVideoId = videoId;

            const wrapper = document.createElement('div');
            wrapper.className = 'helper-checkbox-wrapper';
            wrapper.style.cssText = `
                position: absolute; top: 12px; right: 12px; z-index: 999;
                background: rgba(0,0,0,0.72); padding: 6px; border-radius: 8px;
                border: 1px solid rgba(255,255,255,0.42);
                display: flex; align-items: center; justify-content: center;
            `;

            const checkbox = document.createElement('input');
            checkbox.type = 'checkbox';
            checkbox.className = 'helper-video-selector';
            checkbox.dataset.videoId = videoId;
            checkbox.style.cssText = 'width: 20px; height: 20px; cursor: pointer; margin: 0; accent-color: #fe2c55;';
            checkbox.addEventListener('change', updateCounter);

            wrapper.addEventListener('click', e => e.stopPropagation());
            wrapper.addEventListener('mousedown', e => e.stopPropagation());
            checkbox.addEventListener('click', e => e.stopPropagation());

            wrapper.appendChild(checkbox);
            card.appendChild(wrapper);
        });
    }

    function extractVideoId(href) {
        const match = String(href || '').match(VIDEO_ID_RE);
        return match ? match[1] : null;
    }

    function getSelectedCards() {
        const seen = new Set();
        return [...document.querySelectorAll('.helper-video-selector:checked')]
            .map(cb => ({ cb, card: cb.closest('a[href]'), videoId: cb.dataset.videoId || extractVideoId(cb.closest('a[href]')?.href) }))
            .filter(item => item.card && item.videoId && !seen.has(item.videoId) && seen.add(item.videoId));
    }

    async function postBridge(path, payload) {
        const resp = await fetch(`${BRIDGE_API}${path}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) throw new Error(data.error || `Bridge HTTP ${resp.status}`);
        return data;
    }

    async function prepareBatch(selected) {
        const ids = selected.map(item => item.videoId);
        try {
            const plan = await postBridge('/api/batch', { video_ids: ids, source: location.href });
            setStatus(`🌉 Bridge 已接管 ${plan.video_ids.length}/${ids.length}<br>批次 ${plan.batch_id}`);
            const selectedById = new Map(selected.map(item => [item.videoId, item]));
            return plan.video_ids.map((videoId, index) => ({
                ...selectedById.get(videoId),
                videoId,
                batchId: plan.batch_id,
                delayMs: plan.delays_ms[index] ?? nextDelayMs()
            }));
        } catch (err) {
            console.warn('[批量助手] Python Bridge 不可用，降级为纯前端执行。请运行 python douyin_to_collect.py --server 开启全栈落盘。', err);
            setStatus(`⚠️ Bridge 不可用，降级纯前端<br>${err.message || err}`);
            return selected.map(item => ({ ...item, batchId: null, delayMs: nextDelayMs() }));
        }
    }

    async function reportResult(item, status, detail) {
        if (!item.batchId) return;
        try {
            await postBridge('/api/result', {
                batch_id: item.batchId,
                video_id: item.videoId,
                status,
                status_code: detail?.data?.status_code ?? null,
                http_status: detail?.httpStatus ?? null,
                response: detail?.data ?? detail?.error ?? null
            });
        } catch (err) {
            console.warn('[批量助手] 结果回写 Python Bridge 失败', item.videoId, err);
        }
    }

    async function collectOne(videoId) {
        const body = new URLSearchParams({
            action: '1',
            aweme_id: videoId,
            aweme_type: '0'
        });
        const resp = await fetch(COLLECT_API, {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
            body: body.toString()
        });
        const data = await resp.json();
        return { httpStatus: resp.status, data };
    }

    async function executeBatchCollect() {
        if (isCollecting) return;
        const selected = getSelectedCards();
        if (selected.length === 0) {
            setStatus('⚠️ 请先勾选视频卡片！');
            return;
        }

        isCollecting = true;
        setButtonsDisabled(true);
        const plannedItems = await prepareBatch(selected);
        renderResultList(plannedItems);

        let success = 0;
        let fail = 0;

        for (let i = 0; i < plannedItems.length; i++) {
            const item = plannedItems[i];
            const { cb, videoId } = item;
            setStatus(`收藏中 ${i + 1}/${plannedItems.length}<br>成功:${success} 失败:${fail}`);
            updateResultRow(videoId, 'running', '收藏中…');

            try {
                const result = await collectOne(videoId);
                const code = Number(result.data?.status_code);
                if (result.httpStatus >= 200 && result.httpStatus < 300 && (code === 0 || code === 3)) {
                    success++;
                    cb.checked = false;
                    updateResultRow(videoId, 'success', code === 3 ? '✓ 已收藏' : '✓ 成功');
                    await reportResult(item, 'success', result);
                } else {
                    fail++;
                    const msg = result.data?.status_msg || result.data?.message || `code=${code || result.httpStatus}`;
                    updateResultRow(videoId, 'fail', `× ${msg}`);
                    console.warn('[批量助手] 收藏失败', videoId, result);
                    await reportResult(item, 'fail', result);
                    if (RATE_LIMIT_CODES.has(code)) await sleep(3000 + Math.random() * 4000);
                }
            } catch (err) {
                fail++;
                updateResultRow(videoId, 'fail', `× ${err.message || err}`);
                console.error('[批量助手] 请求异常', videoId, err);
                await reportResult(item, 'fail', { error: err.message || String(err) });
            }

            updateCounter();
            if (i < plannedItems.length - 1) await sleep(item.delayMs);
        }

        setStatus(`✅ 全部完成<br>成功 ${success} 个 / 失败 ${fail} 个`);
        setButtonsDisabled(false);
        isCollecting = false;
    }

    function nextDelayMs() {
        const poissonExtra = -Math.log(1 - Math.random()) * POISSON_MEAN_EXTRA_MS;
        return BASE_DELAY_MS + Math.random() * JITTER_MS + poissonExtra;
    }

    function renderResultList(items) {
        const list = document.getElementById('result-list');
        if (!list) return;
        list.style.display = 'block';
        list.innerHTML = items.map(({ videoId }, index) => `
            <div class="dy-result-row" data-video-id="${videoId}" style="display:flex; gap:6px; justify-content:space-between; padding:3px 0; border-bottom:1px solid rgba(255,255,255,0.06);">
                <span style="color:#bbb;">${index + 1}. ${videoId}</span>
                <span class="dy-result-state" style="color:#aaa;">待处理</span>
            </div>
        `).join('');
    }

    function updateResultRow(videoId, state, text) {
        const row = document.querySelector(`.dy-result-row[data-video-id="${videoId}"]`);
        if (!row) return;
        const stateEl = row.querySelector('.dy-result-state');
        const color = state === 'success' ? '#34d399' : state === 'fail' ? '#fb7185' : '#fbbf24';
        stateEl.textContent = text;
        stateEl.style.color = color;
    }

    function hideResultList() {
        const list = document.getElementById('result-list');
        if (list) {
            list.style.display = 'none';
            list.innerHTML = '';
        }
    }

    function clearSelection() {
        if (isCollecting) return;
        document.querySelectorAll('.helper-video-selector').forEach(cb => cb.checked = false);
        hideResultList();
        updateCounter();
    }

    function setButtonsDisabled(disabled) {
        ['btn-toggle-select', 'btn-execute', 'btn-clear'].forEach(id => {
            const el = document.getElementById(id);
            if (!el) return;
            el.disabled = disabled;
            el.style.opacity = disabled ? '0.55' : '1';
        });
    }

    function sleep(ms) {
        return new Promise(resolve => setTimeout(resolve, ms));
    }

    document.addEventListener('mousedown', (e) => {
        if (!isSelectMode || isCollecting || e.button !== 0 || e.target.closest('#dy-helper-panel')) return;
        isDragging = true;
        startX = e.clientX;
        startY = e.clientY;

        selectionBox = document.createElement('div');
        selectionBox.style.cssText = `
            position: fixed; border: 2px dashed #fe2c55; background: rgba(254, 44, 85, 0.12);
            z-index: 999999; pointer-events: none; left: ${startX}px; top: ${startY}px; width: 0; height: 0;
        `;
        document.body.appendChild(selectionBox);
    });

    document.addEventListener('mousemove', (e) => {
        if (!isDragging || !selectionBox) return;
        selectionBox.style.left = `${Math.min(startX, e.clientX)}px`;
        selectionBox.style.top = `${Math.min(startY, e.clientY)}px`;
        selectionBox.style.width = `${Math.abs(e.clientX - startX)}px`;
        selectionBox.style.height = `${Math.abs(e.clientY - startY)}px`;
    });

    document.addEventListener('mouseup', () => {
        if (!isDragging || !selectionBox) return;
        isDragging = false;

        const boxRect = selectionBox.getBoundingClientRect();
        selectionBox.remove();
        selectionBox = null;
        if (boxRect.width < 10 && boxRect.height < 10) return;

        document.querySelectorAll('.helper-video-selector').forEach(cb => {
            const card = cb.closest('a[href]');
            if (!card) return;
            const cardRect = card.getBoundingClientRect();
            const hit = !(boxRect.right < cardRect.left || boxRect.left > cardRect.right || boxRect.bottom < cardRect.top || boxRect.top > cardRect.bottom);
            if (hit) cb.checked = true;
        });
        updateCounter();
    });

    setInterval(createControlPanel, 2000);
    setInterval(() => {
        if (isSelectMode && !isCollecting) generateCheckboxes();
    }, 1500);
})();
