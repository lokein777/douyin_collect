// ==UserScript==
// @name         抖音批量收藏助手 (v0.5 - 修复版)
// @namespace    http://tampermonkey.net/
// @version      0.5
// @description  修复执行按钮无响应、mousemove性能问题，增加计数显示
// @author       You
// @match        *://*.douyin.com/*
// @grant        none
// ==/UserScript==

(function () {
    'use strict';

    let isSelectMode = false;
    let isDragging = false;
    let startX, startY;
    let selectionBox = null;

    // ==========================================
    // UI 面板
    // ==========================================
    function createControlPanel() {
        if (document.getElementById('dy-helper-panel')) return;

        const panel = document.createElement('div');
        panel.id = 'dy-helper-panel';
        panel.style.cssText = `
            position: fixed; top: 150px; left: 30px; background: #161823; color: white;
            padding: 15px; border-radius: 12px; z-index: 999999;
            box-shadow: 0 4px 20px rgba(0,0,0,0.5); border: 1px solid #2f303a;
            font-family: sans-serif; width: 160px;
        `;

        panel.innerHTML = `
            <h3 style="margin: 0 0 12px 0; font-size: 14px; text-align: center; color: #fe2c55;">批量助手 v0.5</h3>
            <button id="btn-toggle-select" style="width: 100%; margin-bottom: 8px; padding: 6px; cursor: pointer; background: #2f303a; color: white; border: none; border-radius: 6px;">开启批量选择</button>
            <button id="btn-execute" style="width: 100%; padding: 6px; cursor: pointer; background: #fe2c55; color: white; border: none; border-radius: 6px; font-weight: bold; display: none;">执行批量收藏 (0)</button>
            <button id="btn-clear" style="width: 100%; margin-top: 6px; padding: 5px; cursor: pointer; background: #2f303a; color: #aaa; border: none; border-radius: 6px; display: none; font-size: 11px;">清除所有选择</button>
            <div id="status-msg" style="margin-top: 10px; font-size: 11px; color: #aaa; text-align: center;">状态：等待操作<br>(开启后可拖拽框选)</div>
        `;
        document.body.appendChild(panel);

        document.getElementById('btn-toggle-select').addEventListener('click', toggleSelectionMode);

        // ✅ 修复：给执行按钮绑定真正的事件
        document.getElementById('btn-execute').addEventListener('click', executeBatchFavorite);

        // ✅ 新增：清除选择按钮
        document.getElementById('btn-clear').addEventListener('click', () => {
            document.querySelectorAll('.helper-video-selector').forEach(cb => cb.checked = false);
            updateCounter();
        });
    }

    // ==========================================
    // 计数器更新（绑定到所有复选框的 change 事件）
    // ==========================================
    function updateCounter() {
        const total = document.querySelectorAll('.helper-video-selector:checked').length;
        const exeBtn = document.getElementById('btn-execute');
        if (exeBtn) exeBtn.textContent = `执行批量收藏 (${total})`;
    }

    // ==========================================
    // 模式切换
    // ==========================================
    function toggleSelectionMode() {
        const btn = document.getElementById('btn-toggle-select');
        const exeBtn = document.getElementById('btn-execute');
        const clearBtn = document.getElementById('btn-clear');
        const msg = document.getElementById('status-msg');

        isSelectMode = !isSelectMode;

        if (isSelectMode) {
            btn.innerText = '关闭批量选择';
            btn.style.background = '#404254';
            exeBtn.style.display = 'block';
            clearBtn.style.display = 'block';
            msg.innerHTML = '状态：已激活<br><b>(在空白处拖拽框选)</b>';
            generateCheckboxes();
            document.body.style.userSelect = 'none';
        } else {
            btn.innerText = '开启批量选择';
            btn.style.background = '#2f303a';
            exeBtn.style.display = 'none';
            clearBtn.style.display = 'none';
            msg.innerHTML = '状态：等待操作<br>(开启后可拖拽框选)';
            document.querySelectorAll('.helper-checkbox-wrapper').forEach(el => el.remove());
            document.body.style.userSelect = '';
        }
    }

    // ==========================================
    // 生成复选框：尺寸法 + href 双重判断
    // ==========================================
    function generateCheckboxes() {
        const allLinks = document.querySelectorAll('a[href]');

        allLinks.forEach(card => {
            const href = card.getAttribute('href');
            if (!href) return;

            // 同时兼容相对路径 /video/ 和绝对路径 //www.douyin.com/note/
            const isTarget = href.includes('/video/') || href.includes('/note/');
            if (!isTarget) return;

            const rect = card.getBoundingClientRect();
            // 只处理当前可见（有实际尺寸）的卡片
            if (rect.width < 80 || rect.height < 80) return;

            if (card.querySelector('.helper-checkbox-wrapper')) return;

            if (window.getComputedStyle(card).position === 'static') {
                card.style.position = 'relative';
            }

            const wrapper = document.createElement('div');
            wrapper.className = 'helper-checkbox-wrapper';
            wrapper.style.cssText = `
                position: absolute; top: 12px; right: 12px; z-index: 999;
                background: rgba(0,0,0,0.7); padding: 6px; border-radius: 6px;
                border: 1px solid rgba(255,255,255,0.4);
                display: flex; align-items: center; justify-content: center;
            `;

            const checkbox = document.createElement('input');
            checkbox.type = 'checkbox';
            checkbox.className = 'helper-video-selector';
            checkbox.style.cssText = 'width: 20px; height: 20px; cursor: pointer; margin: 0;';

            // ✅ 勾选变化时更新计数
            checkbox.addEventListener('change', updateCounter);

            wrapper.addEventListener('click', e => e.stopPropagation());
            checkbox.addEventListener('click', e => e.stopPropagation());
            wrapper.addEventListener('mousedown', e => e.stopPropagation());

            wrapper.appendChild(checkbox);
            card.appendChild(wrapper);
        });
    }

    // ==========================================
    // ✅ 修复：执行批量收藏（依次打开并点击收藏）
    // ==========================================
    async function executeBatchFavorite() {
        const selected = [...document.querySelectorAll('.helper-video-selector:checked')].reverse();
        const msg = document.getElementById('status-msg');
        const exeBtn = document.getElementById('btn-execute');

        if (selected.length === 0) {
            msg.innerHTML = '⚠️ 请先勾选视频！';
            return;
        }

        exeBtn.disabled = true;
        exeBtn.style.opacity = '0.5';

        let success = 0;
        let fail = 0;

        for (let i = 0; i < selected.length; i++) {
            const cb = selected[i];
            const card = cb.closest('a[href]');
            if (!card) { fail++; continue; }

            msg.innerHTML = `处理中 ${i + 1}/${selected.length}…<br>成功:${success} 失败:${fail}`;

            // 1. 点击卡片打开弹窗
            card.click();
            await sleep(2000); // 等待弹窗加载

            // 2. 尝试找收藏按钮（⚠️ 选择器需在控制台验证后填入）
            const favoriteBtn =
                document.querySelector('[data-e2e="collect-button"]') ||
                document.querySelector('[data-e2e="video-collect"]') ||
                document.querySelector('button[aria-label*="收藏"]');

            if (favoriteBtn) {
                favoriteBtn.click();
                await sleep(600);
                success++;
                cb.checked = false; // 处理完就取消勾选，直观反馈
            } else {
                // 没找到按钮，记录失败
                fail++;
                console.warn('[批量助手] 未找到收藏按钮，请更新选择器', card.href);
            }

            // 3. 关闭弹窗（按 Esc）
            document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true }));
            await sleep(800);
        }

        msg.innerHTML = `✅ 完成！成功 ${success} 个<br>失败 ${fail} 个`;
        exeBtn.disabled = false;
        exeBtn.style.opacity = '1';
        updateCounter();
    }

    function sleep(ms) {
        return new Promise(resolve => setTimeout(resolve, ms));
    }

    // ==========================================
    // 拖拽框选引擎
    // ✅ 修复：mousemove 不再每帧 querySelectorAll
    //    改为 mouseup 时一次性做碰撞检测
    // ==========================================
    document.addEventListener('mousedown', (e) => {
        if (!isSelectMode || e.button !== 0 || e.target.closest('#dy-helper-panel')) return;

        isDragging = true;
        startX = e.clientX;
        startY = e.clientY;

        selectionBox = document.createElement('div');
        selectionBox.style.cssText = `
            position: fixed;
            border: 2px dashed #fe2c55;
            background: rgba(254, 44, 85, 0.12);
            z-index: 999999;
            pointer-events: none;
            left: ${startX}px; top: ${startY}px;
            width: 0; height: 0;
        `;
        document.body.appendChild(selectionBox);
    });

    document.addEventListener('mousemove', (e) => {
        if (!isDragging || !selectionBox) return;

        const left = Math.min(startX, e.clientX);
        const top = Math.min(startY, e.clientY);
        const width = Math.abs(e.clientX - startX);
        const height = Math.abs(e.clientY - startY);

        // ✅ mousemove 只更新视觉框，不做 DOM 查询
        selectionBox.style.left = `${left}px`;
        selectionBox.style.top = `${top}px`;
        selectionBox.style.width = `${width}px`;
        selectionBox.style.height = `${height}px`;
    });

    document.addEventListener('mouseup', (e) => {
        if (!isDragging || !selectionBox) return;
        isDragging = false;

        const boxRect = selectionBox.getBoundingClientRect();
        selectionBox.remove();
        selectionBox = null;

        // 拖拽距离太短视为普通点击，跳过
        if (boxRect.width < 10 && boxRect.height < 10) return;

        // ✅ 碰撞检测放在 mouseup 只做一次，性能友好
        // 直接扫复选框的父卡片，而非所有 a[href]
        document.querySelectorAll('.helper-video-selector').forEach(cb => {
            const cardRect = cb.closest('a[href]').getBoundingClientRect();
            const hit = !(
                boxRect.right < cardRect.left ||
                boxRect.left > cardRect.right ||
                boxRect.bottom < cardRect.top ||
                boxRect.top > cardRect.bottom
            );
            if (hit) {
                cb.checked = true;
            }
        });

        updateCounter();
    });

    // ==========================================
    // 守护进程
    // ==========================================
    setInterval(createControlPanel, 2000);
    setInterval(() => {
        if (isSelectMode) generateCheckboxes();
    }, 1500);

})();
