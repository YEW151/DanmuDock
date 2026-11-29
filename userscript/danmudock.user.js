// ==UserScript==
// @name         DanmuDock 导入
// @namespace    https://github.com/DanmuDock
// @version      0.1.0
// @description  在 B 站视频/番剧/课程页一键把当前链接发给本机小助手（127.0.0.1）
// @author       DanmuDock
// @license      GPL-3.0
// @match        https://www.bilibili.com/video/*
// @match        https://www.bilibili.com/bangumi/play/*
// @match        https://www.bilibili.com/cheese/play/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_registerMenuCommand
// @connect      127.0.0.1
// ==/UserScript==

(function () {
  'use strict';

  const DEFAULT_PORT = 18920;
  const getPort = () => parseInt(GM_getValue('port', DEFAULT_PORT), 10) || DEFAULT_PORT;
  const getToken = () => String(GM_getValue('token', '') || '');

  function toast(text, ms) {
    const box = document.createElement('div');
    box.textContent = text;
    box.style.cssText = 'position:fixed;right:24px;bottom:96px;z-index:2147483647;' +
      'background:rgba(30,30,30,.92);color:#fff;padding:8px 12px;border-radius:6px;' +
      'font-size:13px;max-width:320px;line-height:1.4;box-shadow:0 2px 8px rgba(0,0,0,.3)';
    document.body.appendChild(box);
    setTimeout(() => box.remove(), ms || 3200);
  }

  function ensureToken() {
    if (getToken()) return true;
    const token = prompt('首次使用：请粘贴小助手“设置”里的 token（只保存在本机脚本存储）');
    if (token && token.trim()) {
      GM_setValue('token', token.trim());
      return true;
    }
    return false;
  }

  function send() {
    if (!ensureToken()) {
      alert('还没有 token：打开小助手 → ⋯ → 设置，复制 token 后再点。');
      return;
    }
    toast('正在发给小助手…', 1500);
    GM_xmlhttpRequest({
      method: 'POST',
      url: 'http://127.0.0.1:' + getPort() + '/api/import',
      headers: {
        'Content-Type': 'application/json',
        'X-Bili-Token': getToken(),
      },
      data: JSON.stringify({ target: location.href }),
      timeout: 5000,
      onload(resp) {
        let body = {};
        try { body = JSON.parse(resp.responseText || '{}'); } catch (e) { /* ignore */ }
        if (resp.status === 200 && body.ok) {
          toast('已发给小助手：' + (body.target || ''));
        } else if (resp.status === 403) {
          toast('token 不正确：请在小助手设置里复制最新 token');
        } else {
          toast('导入失败（HTTP ' + resp.status + '）：' + (body.error || ''));
        }
      },
      onerror() {
        toast('连不上小助手：确认它已启动，端口 ' + getPort() + ' 未被占用');
      },
      ontimeout() {
        toast('小助手没有响应（超时）');
      },
    });
  }

  function addButton() {
    if (document.getElementById('bili-danmaku-import-btn')) return;
    const btn = document.createElement('button');
    btn.id = 'bili-danmaku-import-btn';
    btn.textContent = '投弹幕到 PotPlayer';
    btn.title = '把当前页面链接发给本机小助手（Ctrl+Alt+D 也可打开小窗）';
    btn.style.cssText = 'position:fixed;right:24px;bottom:64px;z-index:2147483647;' +
      'background:#1e88e5;color:#fff;border:none;border-radius:18px;padding:8px 14px;' +
      'font-size:13px;cursor:pointer;box-shadow:0 2px 8px rgba(0,0,0,.25)';
    btn.addEventListener('click', send);
    document.body.appendChild(btn);
  }

  GM_registerMenuCommand('导入当前页到 PotPlayer', send);
  GM_registerMenuCommand('设置小助手端口', () => {
    const value = prompt('小助手本地 HTTP 端口（默认 18920）', String(getPort()));
    if (value && /^\d+$/.test(value.trim())) {
      GM_setValue('port', parseInt(value.trim(), 10));
      toast('端口已保存：' + value.trim());
    }
  });
  GM_registerMenuCommand('设置小助手 token', () => {
    const value = prompt('粘贴小助手“设置”里的 token', getToken());
    if (value && value.trim()) {
      GM_setValue('token', value.trim());
      toast('token 已保存');
    }
  });

  window.addEventListener('load', addButton);
  // B 站是 SPA，切页后按钮可能被清掉；低频补回
  setInterval(addButton, 5000);
})();
