/* Port-Light locales: frontend/locales/{en,fr,de,es,zh-CN,zh-TW,ja}.json */

(function (global) {
  'use strict';

  var SUPPORTED = ['en', 'fr', 'de', 'es', 'zh-CN', 'zh-TW', 'ja'];
  var CACHE_BUST = '133';
  var cache = {};
  var inflight = {};
  var dict = {};
  var locale = 'en';
  var fallback = {};
  var sampleKeys = new Map();
  var loadGen = 0;
  var initialLocale = null;
  var initialLoad = null;

  function setSampleCopies(catalogs) {
    sampleKeys.clear();
    if (!catalogs || !catalogs.en) return;
    Object.keys(catalogs).forEach(function (code) {
      Object.keys(catalogs[code]).forEach(function (key) {
        var value = catalogs[code][key];
        if (typeof value === 'string' && typeof catalogs.en[key] === 'string') sampleKeys.set(value, key);
      });
    });
    applySampleCopies();
  }

  function sampleText(value) {
    return sampleKeys.has(value) ? t('preview.' + sampleKeys.get(value)) : value;
  }

  function applySampleCopies() {
    if (!sampleKeys.size) return;
    // Preview examples follow the locale; arbitrary user text stays untouched.
    var walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    var node;
    while ((node = walker.nextNode())) {
      if (node.parentElement.closest('script, style, code, pre, select')) continue;
      var value = node.textContent.trim();
      var translated = sampleText(value);
      if (translated !== value) node.textContent = node.textContent.replace(value, translated);
    }
    document.querySelectorAll('[name="host_name"], [name="host_description"], [data-peer-field="name"], [data-peer-field="description"], [name="label"]').forEach(function (input) {
      var translated = sampleText(input.value);
      if (translated !== input.value) input.value = translated;
    });
  }

  function lookup(tree, key) {
    if (!tree) return undefined;
    var parts = key.split('.');
    var cur = tree;
    for (var i = 0; i < parts.length; i++) {
      if (cur == null || typeof cur !== 'object') return undefined;
      cur = cur[parts[i]];
    }
    return typeof cur === 'string' ? cur : undefined;
  }

  function interpolate(text, vars) {
    if (!vars) return text;
    return text.replace(/\{(\w+)\}/g, function (_, name) {
      return vars[name] == null ? '{' + name + '}' : String(vars[name]);
    });
  }

  function matchLocale(raw) {
    if (!raw) return null;
    var tag = String(raw).replace(/_/g, '-');
    var lower = tag.toLowerCase();
    if (lower === 'zh-cn' || lower === 'zh-hans' || lower.indexOf('zh-hans') === 0 || lower === 'zh-sg' || lower === 'zh-my') {
      return 'zh-CN';
    }
    if (lower === 'zh-tw' || lower === 'zh-hk' || lower === 'zh-mo' || lower === 'zh-hant' || lower.indexOf('zh-hant') === 0) {
      return 'zh-TW';
    }
    if (lower === 'zh') return 'zh-CN';
    if (lower === 'ja' || lower.indexOf('ja-') === 0) return 'ja';
    if (lower === 'en' || lower.indexOf('en-') === 0) return 'en';
    if (lower === 'fr' || lower.indexOf('fr-') === 0) return 'fr';
    if (lower === 'de' || lower.indexOf('de-') === 0) return 'de';
    if (lower === 'es' || lower.indexOf('es-') === 0) return 'es';
    for (var i = 0; i < SUPPORTED.length; i++) {
      if (SUPPORTED[i].toLowerCase() === lower) return SUPPORTED[i];
    }
    return null;
  }

  function detectBrowser() {
    var list = [];
    try {
      if (navigator.languages && navigator.languages.length) {
        list = navigator.languages;
      } else if (navigator.language) {
        list = [navigator.language];
      }
    } catch (e) {}
    for (var i = 0; i < list.length; i++) {
      var hit = matchLocale(list[i]);
      if (hit) return hit;
    }
    return 'en';
  }

  function storedPreference() {
    try {
      var s = JSON.parse(localStorage.getItem('port-light-settings') || '{}');
      if (s.locale) return s.locale;
    } catch (e) {}
    return 'auto';
  }

  function resolve(pref) {
    var wanted = pref == null || pref === '' ? storedPreference() : pref;
    if (!wanted || wanted === 'auto') return detectBrowser();
    return matchLocale(wanted) || detectBrowser();
  }

  function applyLang() {
    document.documentElement.lang = locale;
    document.documentElement.setAttribute('data-locale', locale);
  }

  function applyDom() {
    applyLang();
    document.querySelectorAll('[data-i18n]').forEach(function (el) {
      el.textContent = t(el.getAttribute('data-i18n'));
    });
    document.querySelectorAll('[data-i18n-placeholder]').forEach(function (el) {
      el.setAttribute('placeholder', t(el.getAttribute('data-i18n-placeholder')));
    });
    document.querySelectorAll('[data-i18n-title]').forEach(function (el) {
      var text = t(el.getAttribute('data-i18n-title'));
      el.setAttribute('title', text);
      el.setAttribute('aria-label', text);
    });
    document.querySelectorAll('[data-i18n-aria]').forEach(function (el) {
      el.setAttribute('aria-label', t(el.getAttribute('data-i18n-aria')));
    });
    applySampleCopies();
    document.documentElement.setAttribute('data-i18n-ready', '');
  }

  function t(key, vars) {
    var raw = lookup(dict, key);
    if (raw == null) raw = lookup(fallback, key);
    if (raw == null) raw = key;
    return interpolate(raw, vars);
  }

  function fetchLocale(code) {
    if (cache[code]) return Promise.resolve(cache[code]);
    if (inflight[code]) return inflight[code];
    inflight[code] = fetch('/static/locales/' + code + '.json?v=' + CACHE_BUST, { credentials: 'same-origin' })
      .then(function (res) {
        if (!res.ok) throw new Error('locale ' + code);
        return res.json();
      })
      .then(function (data) {
        cache[code] = data;
        delete inflight[code];
        return data;
      }, function (err) {
        delete inflight[code];
        throw err;
      });
    return inflight[code];
  }

  function load(pref) {
    var next = resolve(pref);
    if (initialLoad && next === initialLocale) {
      return initialLoad;
    }
    initialLoad = null;
    initialLocale = null;
    var gen = ++loadGen;
    var jobs = [fetchLocale(next)];
    if (next !== 'en' && !cache.en) jobs.push(fetchLocale('en'));
    return Promise.all(jobs).then(function () {
      if (gen !== loadGen) return locale;
      locale = next;
      dict = cache[next] || cache.en || {};
      fallback = cache.en || dict;
      applyDom();
      return locale;
    }).catch(function () {
      if (gen !== loadGen) return locale;
      initialLoad = null;
      initialLocale = null;
      locale = 'en';
      dict = cache.en || {};
      fallback = dict;
      applyDom();
      return locale;
    });
  }

  global.PortLightI18n = {
    supported: SUPPORTED,
    matchLocale: matchLocale,
    resolve: resolve,
    load: load,
    t: t,
    applyDom: applyDom,
    setSampleCopies: setSampleCopies,
    sampleText: sampleText,
    applySampleCopies: applySampleCopies,
    locale: function () { return locale; },
  };

  if (typeof fetch === 'function') {
    try {
      var bootLocale = resolve();
      var bootPromise = load(bootLocale);
      initialLocale = bootLocale;
      initialLoad = bootPromise;
    } catch (e) {}
  }
})(window);
