(function (global) {
    'use strict';

    var TVApp = global.TVApp = global.TVApp || {};
    var cfg = TVApp.config;
    var i18n = TVApp.i18n;
    var db = TVApp.db;
    var utils = TVApp.utils;
    var escapeHtml = utils.escapeHtml;

    var DOCK_IDS = ['tv', 'apps', 'services', 'cast', 'guide', 'lang'];
    var CAST_TABS = ['webrtc', 'media', 'airplay', 'chromecast', 'hdmi'];
    var CAST_TAB_ICONS = {
        webrtc: 'fa-wifi',
        media: 'fa-photo-video',
        airplay: 'fa-mobile-alt',
        chromecast: 'fa-tv',
        hdmi: 'fa-plug'
    };

    var state = {
        activeOverlay: null, // null | 'apps' | 'services' | 'cast' | 'guide'
        webrtcStreaming: false,
        castMode: null, // null | 'webrtc' | 'media'
        activeMedia: null,
        dockIndex: 0,
        appsIndex: 0,
        serviceIndex: 0,
        castTabIndex: 0,
        guestNameValue: null,
        hasLoadedGuest: false,
        roomPin: utils.getOrCreateFallbackPin(cfg.ROOM),
        hotel: Object.assign({}, cfg.HOTEL_DEFAULTS),
        manualLangOverride: false,
        toastShowing: false,
        toastQueue: [],
        toastHideTimer: null
    };

    function $(id) {
        return global.document.getElementById(id);
    }

    function setDpadDownBlocked(blocked) {
        try {
            if (global.TVIP && typeof global.TVIP.setDpadDownBlocked === 'function') {
                global.TVIP.setDpadDownBlocked(!!blocked);
            }
        } catch (e) { }
    }

    function fitGuestName() {
        var el = $('guestName');
        if (!el || el.classList.contains('is-loading')) return;
        var s = parseFloat(global.getComputedStyle(global.document.documentElement).getPropertyValue('--stage-scale')) || 1;
        var maxHeight = 190 * s;
        var maxFont = 82;
        var minFont = 44;
        el.style.fontSize = maxFont + 'px';
        for (var size = maxFont; size >= minFont; size -= 2) {
            el.style.fontSize = size + 'px';
            if (el.getBoundingClientRect().height <= maxHeight) break;
        }
    }

    function applyStageScale() {
        var rootStyle = global.getComputedStyle(global.document.documentElement);
        var w = parseFloat(rootStyle.getPropertyValue('--stage-w')) || 1920;
        var h = parseFloat(rootStyle.getPropertyValue('--stage-h')) || 1080;
        var scale = Math.min(global.innerWidth / w, global.innerHeight / h);
        global.document.documentElement.style.setProperty('--stage-scale', String(scale));
        fitGuestName();
    }

    /* --- Toast Notifications --- */
    function showToast(message) {
        var host = $('toastHost');
        var text = $('toastText');
        if (!host || !text) return;
        text.textContent = message;
        host.style.display = 'block';
        host.style.opacity = '0';
        if (typeof host.animate === 'function') {
            host.animate(
                [{ opacity: 0 }, { opacity: 1 }],
                { duration: 180, easing: 'ease-out', fill: 'forwards' }
            );
        } else {
            host.style.opacity = '1';
        }
        if (state.toastHideTimer) global.clearTimeout(state.toastHideTimer);
        state.toastHideTimer = global.setTimeout(function () {
            if (typeof host.animate === 'function') {
                host.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 220, easing: 'ease-in', fill: 'forwards' });
            }
            global.setTimeout(function () {
                host.style.display = 'none';
                state.toastShowing = false;
                flushToastQueue();
            }, 240);
        }, 5000);
    }

    function flushToastQueue() {
        if (state.toastShowing) return;
        var next = state.toastQueue.shift();
        if (!next) return;
        state.toastShowing = true;
        showToast(next);
    }

    function enqueueToast(message) {
        if (!message) return;
        state.toastQueue.push(message);
        flushToastQueue();
    }

    async function pollNotificationsOnce() {
        if (cfg.IS_ADMIN || cfg.IS_RECEPTION || cfg.IS_GUEST_MOBILE || !db.isReady()) return;
        var lastKey = 'NOTIF_LAST_SEEN_' + (cfg.ROOM || 'ALL');
        var lastSeen = '';
        try { lastSeen = (global.localStorage.getItem(lastKey) || '').trim(); } catch (e) { }

        if (!lastSeen) {
            try { global.localStorage.setItem(lastKey, new Date().toISOString()); } catch (e2) { }
            return;
        }

        var rows = await db.fetchNewNotifications(cfg.ROOM, lastSeen, {
            pin: cfg.PIN_PARAM || state.roomPin,
            deviceId: utils.getScreenDeviceId(cfg.IS_LOBBY ? 'lobby' : (cfg.IS_SIMULATOR ? 'sim' : 'web'))
        });
        if (!rows || rows.length === 0) return;

        var maxTs = lastSeen;
        for (var i = 0; i < rows.length; i++) {
            var r = rows[i];
            var msg = String((r && r.message) || '').trim();
            var created = String((r && r.created_at) || '').trim();
            if (created && created > maxTs) maxTs = created;
            if (msg) enqueueToast(msg);
        }
        if (maxTs !== lastSeen) {
            try { global.localStorage.setItem(lastKey, maxTs); } catch (e3) { }
        }
    }

    /* --- Guest & Settings Rendering --- */
    function renderGuestName() {
        var el = $('guestName');
        var roomPill = $('roomPill');
        var roomText = $('roomNumberText');
        var pinPill = $('roomPinPill');
        var pinBadgeVal = $('roomPinBadgeValue');
        if (roomPill && roomText) {
            if (cfg.ROOM) {
                roomPill.style.display = 'inline-flex';
                roomText.innerText = cfg.ROOM;
            } else {
                roomPill.style.display = 'none';
            }
        }
        if (pinPill && pinBadgeVal) {
            if (cfg.ROOM) {
                pinPill.style.display = 'inline-flex';
                pinBadgeVal.innerText = state.roomPin;
            } else {
                pinPill.style.display = 'none';
            }
        }
        if (!el) return;
        if (!state.hasLoadedGuest) return;
        el.classList.remove('is-loading');
        el.innerText = state.guestNameValue || i18n.dict().defaultGuest;
        fitGuestName();
        populateMobileQr($('heroQrBox'), $('heroQrTitle'), null, i18n.dict().heroQrLabel);
    }

    async function fetchHotelSettings() {
        try {
            var cached = JSON.parse(global.localStorage.getItem('HOTEL_SETTINGS_CACHE') || 'null');
            if (cached) Object.assign(state.hotel, cached);
        } catch (e) { }

        var remote = await db.fetchHotelSettings();
        if (!remote) return;
        state.hotel.hotelNameAr = remote.hotel_name_ar || state.hotel.hotelNameAr;
        state.hotel.hotelNameEn = remote.hotel_name_en || state.hotel.hotelNameEn;
        state.hotel.companyNameAr = remote.company_name_ar || state.hotel.companyNameAr;
        state.hotel.companyNameEn = remote.company_name_en || state.hotel.companyNameEn;
        state.hotel.cityNameAr = remote.city_name_ar || state.hotel.cityNameAr;
        state.hotel.cityNameEn = remote.city_name_en || state.hotel.cityNameEn;
        state.hotel.prayerCity = remote.prayer_city || state.hotel.city;
        state.hotel.prayerCountry = remote.prayer_country || state.hotel.country;
        state.hotel.lat = remote.lat || state.hotel.lat;
        state.hotel.lon = remote.lon || state.hotel.lon;
        state.hotel.wifiName = remote.wifi_name || state.hotel.wifiName;
        state.hotel.wifiPass = remote.wifi_pass || state.hotel.wifiPass;
        state.hotel.receptionExt = remote.reception_ext || state.hotel.receptionExt;
        state.hotel.breakfastHours = remote.breakfast_hours || state.hotel.breakfastHours;
        state.hotel.checkoutTime = remote.checkout_time || state.hotel.checkoutTime;
        state.hotel.hotelLogoUrl = remote.hotel_logo_url || null;
        cfg.PUBLIC_URL = (remote.public_url && /^https?:\/\//i.test(remote.public_url))
            ? String(remote.public_url).replace(/\/+$/, '')
            : null;
        try { global.localStorage.setItem('HOTEL_SETTINGS_CACHE', JSON.stringify(state.hotel)); } catch (e2) { }
        applyLanguageToDom();
        if (state.activeOverlay === 'guide') renderGuideModal();
        if (state.activeOverlay === 'cast') renderCastModal();
    }

    async function fetchGuest() {
        if (cfg.IS_ADMIN || cfg.IS_RECEPTION || cfg.IS_GUEST_MOBILE || cfg.IS_LOBBY) return;
        if (!cfg.ROOM) {
            state.guestNameValue = null;
            state.hasLoadedGuest = true;
            renderGuestName();
            return;
        }

        var prevPin = state.roomPin;
        var prevName = state.guestNameValue;
        var wasLoaded = state.hasLoadedGuest;
        var cacheKey = 'GUEST_NAME_CACHE_' + cfg.ROOM;
        var screenDevId = utils.getScreenDeviceId(cfg.IS_SIMULATOR ? 'sim' : 'web');
        var profile = await db.fetchGuestProfile(cfg.ROOM, {
            pin: cfg.PIN_PARAM || state.roomPin,
            deviceId: screenDevId
        });

        if (profile && profile._offline) {
            try {
                var cachedName = global.localStorage.getItem(cacheKey);
                if (cachedName) state.guestNameValue = cachedName;
            } catch (e) { }
            state.hasLoadedGuest = true;
            renderGuestName();
            return;
        }

        state.guestNameValue = (profile && profile.full_name) ? String(profile.full_name).trim() : null;
        try {
            if (state.guestNameValue) global.localStorage.setItem(cacheKey, state.guestNameValue);
            else global.localStorage.removeItem(cacheKey);
        } catch (e2) { }

        if (profile && profile.cast_pin && /^\d{4}$/.test(String(profile.cast_pin).trim())) {
            var nextPin = String(profile.cast_pin).trim();
            var pinChanged = (nextPin !== state.roomPin);
            state.roomPin = nextPin;
            try { global.localStorage.setItem('ROOM_CAST_PIN_' + cfg.ROOM, state.roomPin); } catch (e3) { }
            if (pinChanged && TVApp.webrtcCast && state.castMode !== 'webrtc') {
                startCastReceiver();
            }
        } else if (profile === null) {
            await db.syncTvPin(cfg.ROOM, state.roomPin, screenDevId);
        }
        if (!state.manualLangOverride && profile && (profile.preferred_lang === 'ar' || profile.preferred_lang === 'en')) {
            if (profile.preferred_lang !== i18n.getLang()) {
                i18n.setLang(profile.preferred_lang);
                applyLanguageToDom();
            }
        }
        state.hasLoadedGuest = true;
        renderGuestName();

        if (prevPin !== state.roomPin || (wasLoaded && prevName && !state.guestNameValue)) {
            if (wasLoaded) {
                clearCastStage();
            }
            syncWebrtcReceiver();
            if (state.activeOverlay === 'cast') renderCastModal();
            if (state.activeOverlay === 'guide') renderGuideModal();
        }
    }

    function clearCastStage() {
        var stage = $('webrtcCastStage');
        var img = $('tvCastImage');
        var video = $('tvCastVideo');
        state.webrtcStreaming = false;
        state.castMode = null;
        state.activeMedia = null;
        if (img) {
            img.style.display = 'none';
            img.removeAttribute('src');
        }
        if (video) {
            try { video.pause(); } catch (e) {}
            video.srcObject = null;
            video.removeAttribute('src');
            video.style.display = 'block';
            try { video.load(); } catch (e2) {}
        }
        if (stage) stage.style.display = 'none';
        if (!state.activeOverlay) setDpadDownBlocked(false);
    }

    function applyMediaControlsToDom(media) {
        var video = $('tvCastVideo');
        if (!video || !media || state.castMode !== 'media' || media.kind !== 'video') return;
        video.muted = !!media.muted;
        if (media.paused) {
            try { video.pause(); } catch (e) {}
        } else {
            var p = video.play();
            if (p && typeof p.catch === 'function') {
                p.catch(function () {
                    video.muted = true;
                    video.play().catch(function () {});
                });
            }
        }
    }

    function showMediaCast(media) {
        if (!media || !media.url) return;
        if (state.castMode === 'webrtc' && TVApp.webrtcCast) {
            TVApp.webrtcCast.stopBroadcastFromTv();
        }
        var stage = $('webrtcCastStage');
        var img = $('tvCastImage');
        var video = $('tvCastVideo');
        var label = $('webrtcCastBannerText');
        var stopBtn = $('webrtcStopTvBtn');
        var d = i18n.dict();
        if (label) label.innerText = d.castMediaActiveBanner + (media.filename ? (' • ' + media.filename) : '');
        if (stopBtn) stopBtn.innerText = d.castWebrtcStopBtn;
        closeAllOverlays();
        state.webrtcStreaming = true;
        state.castMode = 'media';
        state.activeMedia = media;
        setDpadDownBlocked(true);

        if (media.kind === 'image') {
            if (video) {
                try { video.pause(); } catch (e) {}
                video.srcObject = null;
                video.removeAttribute('src');
                video.style.display = 'none';
            }
            if (img) {
                img.src = media.url;
                img.style.display = 'block';
            }
        } else {
            if (img) {
                img.style.display = 'none';
                img.removeAttribute('src');
            }
            if (video) {
                video.srcObject = null;
                video.style.display = 'block';
                video.loop = true;
                video.playsInline = true;
                video.muted = !!media.muted;
                if (video.getAttribute('src') !== media.url) {
                    video.src = media.url;
                    video.load();
                }
                applyMediaControlsToDom(media);
            }
        }
        if (stage) stage.style.display = 'block';
    }

    async function openWebLiveTv() {
        var url = '/api/channel1/video';
        var title = 'مساكن النزهة — القناة الترحيبية #1';
        if (db && db.getHotelChannel1Info) {
            var info = await db.getHotelChannel1Info();
            if (info && info.active && info.channel && info.channel.url) {
                url = info.channel.url;
                title = info.channel.title || title;
            }
        }
        var stage = $('webrtcCastStage');
        var img = $('tvCastImage');
        var video = $('tvCastVideo');
        var label = $('webrtcCastBannerText');
        var stopBtn = $('webrtcStopTvBtn');
        if (label) label.innerText = '📺 ' + title;
        if (stopBtn) stopBtn.innerText = i18n.dict().castWebrtcStopBtn;
        closeAllOverlays();
        state.webrtcStreaming = true;
        state.castMode = 'live_tv';
        state.activeMedia = null;
        setDpadDownBlocked(true);
        if (img) {
            img.style.display = 'none';
            img.removeAttribute('src');
        }
        if (video) {
            video.srcObject = null;
            video.style.display = 'block';
            video.loop = true;
            video.playsInline = true;
            var inFrame = false;
            try { inFrame = global.self !== global.top; } catch (e) { inFrame = true; }
            video.muted = inFrame;
            video.src = url;
            video.load();
            var p = video.play();
            if (p && typeof p.catch === 'function') {
                p.catch(function () {
                    video.muted = true;
                    video.play().catch(function () {});
                });
            }
        }
        if (stage) stage.style.display = 'block';
        sendWebScreenHeartbeat();
    }

    function stopActiveCastFromTv() {
        var roomTag = cfg.ROOM || '101';
        if (state.castMode === 'live_tv') {
            clearCastStage();
            sendWebScreenHeartbeat();
            return;
        }
        if (state.castMode === 'media') {
            clearCastStage();
            if (db && db.controlRoomMedia) {
                db.controlRoomMedia(roomTag, state.roomPin, 'stop').catch(function () {});
            }
            sendWebScreenHeartbeat();
            return;
        }
        if (TVApp.webrtcCast) {
            TVApp.webrtcCast.stopBroadcastFromTv();
        } else {
            clearCastStage();
        }
        sendWebScreenHeartbeat();
    }

    function syncWebrtcReceiver() {
        if (!TVApp.webrtcCast || cfg.IS_ADMIN || cfg.IS_RECEPTION || cfg.IS_GUEST_MOBILE) return;
        var roomTag = cfg.ROOM || '101';
        TVApp.webrtcCast.startReceiver(roomTag, state.roomPin, {
            onStream: function (stream) {
                var stage = $('webrtcCastStage');
                var img = $('tvCastImage');
                var video = $('tvCastVideo');
                var label = $('webrtcCastBannerText');
                var stopBtn = $('webrtcStopTvBtn');
                if (label) label.innerText = i18n.dict().castWebrtcActiveBanner;
                if (stopBtn) stopBtn.innerText = i18n.dict().castWebrtcStopBtn;
                closeAllOverlays();
                state.webrtcStreaming = true;
                state.castMode = 'webrtc';
                state.activeMedia = null;
                setDpadDownBlocked(true);
                if (img) {
                    img.style.display = 'none';
                    img.removeAttribute('src');
                }
                if (video) {
                    video.removeAttribute('src');
                    video.loop = false;
                    video.style.display = 'block';
                    video.muted = false;
                    video.srcObject = stream;
                    var playPromise = video.play();
                    if (playPromise && typeof playPromise.catch === 'function') {
                        playPromise.catch(function () {
                            video.muted = true;
                            video.play().catch(function () { });
                        });
                    }
                }
                if (stage) stage.style.display = 'block';
            },
            onStop: function () {
                if (state.castMode !== 'media') clearCastStage();
            },
            onMediaStart: function (media) {
                showMediaCast(media);
            },
            onMediaControl: function (_action, media) {
                if (media) {
                    state.activeMedia = media;
                    applyMediaControlsToDom(media);
                }
            },
            onMediaStop: function () {
                if (state.castMode === 'media') clearCastStage();
            },
            onRoomReset: function () {
                clearCastStage();
                state.manualLangOverride = false;
                fetchGuest();
            }
        });
        if (db && db.getCurrentRoomMedia) {
            db.getCurrentRoomMedia(roomTag, state.roomPin).then(function (res) {
                if (res && res.active && res.media && state.castMode !== 'webrtc') {
                    showMediaCast(res.media);
                } else if (res && !res.active && state.castMode === 'media') {
                    clearCastStage();
                }
            }).catch(function () {});
        }
    }

    /* --- Dock & Static Translations --- */
    function renderDock() {
        var dock = $('actionDock');
        if (!dock) return;
        var d = i18n.dict().dock;
        var items = [
            { id: 'tv', icon: 'fa-tv', title: d.tvTitle, sub: d.tvSub },
            { id: 'apps', icon: 'fa-film', title: d.appsTitle, sub: d.appsSub },
            { id: 'services', icon: 'fa-concierge-bell', title: d.servicesTitle, sub: d.servicesSub },
            { id: 'cast', icon: 'fa-laptop', title: d.castTitle, sub: d.castSub },
            { id: 'guide', icon: 'fa-hotel', title: d.guideTitle, sub: d.guideSub },
            { id: 'lang', icon: 'fa-language', title: d.langTitle, sub: d.langSub }
        ];

        dock.innerHTML = items.map(function (it, idx) {
            var focused = (state.activeOverlay === null && idx === state.dockIndex) ? ' is-focused' : '';
            return '<button type="button" class="dock-btn' + focused + '" data-dock-idx="' + idx + '" data-dock-id="' + it.id + '">' +
                '<span class="dock-accent"></span>' +
                '<div class="dock-btn-head"><i class="fas ' + it.icon + '"></i><span class="dock-btn-title">' + escapeHtml(it.title) + '</span></div>' +
                '<span class="dock-btn-sub">' + escapeHtml(it.sub) + '</span>' +
                '</button>';
        }).join('');

        dock.querySelectorAll('button[data-dock-idx]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var idx = Number(btn.getAttribute('data-dock-idx') || '0') || 0;
                state.dockIndex = idx;
                updateDockFocus();
                activateDockItem(DOCK_IDS[idx]);
            });
        });
    }

    function updateDockFocus() {
        var dock = $('actionDock');
        if (!dock) return;
        dock.querySelectorAll('.dock-btn').forEach(function (el, idx) {
            el.classList.toggle('is-focused', state.activeOverlay === null && idx === state.dockIndex);
        });
    }

    function applyLanguageToDom() {
        var d = i18n.dict();
        var isEn = i18n.getLang() === 'en';
        var setText = function (id, txt) {
            var el = $(id);
            if (el) el.innerText = txt;
        };

        setText('hotelNameText', isEn ? (state.hotel.hotelNameEn || d.hotelBrand) : (state.hotel.hotelNameAr || d.hotelBrand));
        setText('brandCityText', isEn ? (state.hotel.cityNameEn || d.cityLabel) : (state.hotel.cityNameAr || d.cityLabel));
        setText('weatherCityText', isEn ? (state.hotel.cityNameEn || d.cityShort || d.cityLabel) : (state.hotel.cityNameAr || d.cityShort || d.cityLabel));
        setText('roomLabelText', d.roomLabel);
        setText('roomPinLabelText', d.roomPinPillLabel);
        setText('stayLabelText', d.stayLabel);
        setText('stayValueText', d.stayValue);
        setText('welcomeSubText', d.welcomeSub);
        setText('heroWatchLabel', d.heroWatchLabel);
        setText('heroServicesLabel', d.heroServicesLabel);
        setText('heroQrTitle', d.heroQrLabel);
        setText('heroQrSub', d.heroQrSub);
        setText('companyNameText', isEn ? (state.hotel.companyNameEn || d.companyName) : (state.hotel.companyNameAr || d.companyName));
        setText('companySubText', isEn ? (state.hotel.companyNameAr || d.companySub) : (state.hotel.companyNameEn || d.companySub));
        var logoUrl = state.hotel.hotelLogoUrl || 'assets/maqam-emblem.svg';
        global.document.querySelectorAll('.brand-emblem, #logoContainer img').forEach(function (im) {
            im.src = logoUrl;
        });

        var hintEl = $('remoteHint');
        if (hintEl) hintEl.innerHTML = d.remoteHintHtml;

        document.querySelectorAll('[data-close-label]').forEach(function (btn) {
            btn.innerText = d.closeBtn;
        });

        renderGuestName();
        renderDock();
        TVApp.widgets.refreshLanguage();

        if (state.activeOverlay === 'apps') renderAppsList();
        if (state.activeOverlay === 'services') renderServicesModal();
        if (state.activeOverlay === 'cast') renderCastModal();
        if (state.activeOverlay === 'guide') renderGuideModal();
    }

    /* --- Overlay Open / Close --- */
    function closeAllOverlays() {
        state.activeOverlay = null;
        setDpadDownBlocked(false);
        ['appsMenu', 'servicesModal', 'castModal', 'guideModal'].forEach(function (id) {
            var el = $(id);
            if (el) el.style.display = 'none';
        });
        updateDockFocus();
    }

    function openOverlay(name) {
        closeAllOverlays();
        state.activeOverlay = name;
        setDpadDownBlocked(true);
        updateDockFocus();
    }

    /* --- Apps Drawer --- */
    function renderAppsList() {
        var d = i18n.dict();
        var lang = i18n.getLang();
        var titleEl = $('appsTitle');
        var hintEl = $('appsHint');
        var listEl = $('appsList');
        if (titleEl) titleEl.innerText = d.appsModalTitle;
        if (hintEl) hintEl.innerText = d.appsHint;
        if (!listEl) return;

        listEl.innerHTML = cfg.ENTERTAINMENT_APPS.map(function (a, idx) {
            var focused = idx === state.appsIndex ? ' is-focused' : '';
            var label = lang === 'en' ? a.nameEn : a.nameAr;
            return '<button type="button" class="app-item' + focused + '" data-app-idx="' + idx + '">' +
                '<span class="app-logo ' + a.cls + '">' + escapeHtml(a.logo) + '</span>' +
                '<span>' + escapeHtml(label) + '</span>' +
                '</button>';
        }).join('');

        listEl.querySelectorAll('button[data-app-idx]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                state.appsIndex = Number(btn.getAttribute('data-app-idx') || '0') || 0;
                launchFocusedApp();
            });
        });
    }

    function openAppsMenu() {
        var menu = $('appsMenu');
        if (!menu) return;
        openOverlay('apps');
        state.appsIndex = 0;
        renderAppsList();
        menu.style.display = 'block';
    }

    function launchFocusedApp() {
        var app = cfg.ENTERTAINMENT_APPS[state.appsIndex];
        if (!app) return;
        closeAllOverlays();
        global.location.href = 'tvip://launch?id=' + encodeURIComponent(app.id);
    }

    /* --- Room Services Modal --- */
    async function loadRecentRoomRequests() {
        var listEl = $('servicesRecentList');
        var titleEl = $('servicesRecentTitle');
        var d = i18n.dict();
        if (titleEl) titleEl.innerText = d.recentRequestsTitle;
        if (!listEl) return;

        if (!cfg.ROOM) {
            listEl.innerHTML = '<div class="recent-empty">' + escapeHtml(d.recentRequestsEmpty) + '</div>';
            return;
        }
        var rows = await db.listRoomRequests(cfg.ROOM, {
            pin: cfg.PIN_PARAM || state.roomPin,
            deviceId: utils.getScreenDeviceId(cfg.IS_SIMULATOR ? 'sim' : 'web')
        });
        if (!rows || rows.length === 0) {
            listEl.innerHTML = '<div class="recent-empty">' + escapeHtml(d.recentRequestsEmpty) + '</div>';
            return;
        }
        listEl.innerHTML = rows.slice(0, 4).map(function (r) {
            var done = r.status === 'done';
            var badgeCls = done ? 'req-badge is-done' : 'req-badge is-pending';
            var badgeTxt = done ? d.statusDone : d.statusPending;
            var label = i18n.translateRequestType(r.request_type || '');
            return '<div class="recent-row">' +
                '<span class="recent-label">' + escapeHtml(label) + '</span>' +
                '<span class="' + badgeCls + '">' + escapeHtml(badgeTxt) + '</span>' +
                '</div>';
        }).join('');
    }

    function renderServicesModal() {
        var d = i18n.dict();
        var lang = i18n.getLang();
        var titleEl = $('servicesModalTitle');
        var gridEl = $('servicesGrid');
        var statusEl = $('servicesStatus');
        if (titleEl) titleEl.innerHTML = '<i class="fas fa-concierge-bell"></i><span>' + escapeHtml(d.servicesModalTitle) + '</span>';
        if (statusEl) {
            statusEl.className = 'service-status';
            statusEl.innerText = cfg.ROOM ? '' : d.servicesNoteNoRoom;
        }
        if (!gridEl) return;

        gridEl.innerHTML = cfg.GUEST_REQUEST_TYPES.map(function (req, idx) {
            var focused = idx === state.serviceIndex ? ' is-focused' : '';
            var label = lang === 'en' ? req.en : req.ar;
            return '<button type="button" class="service-option' + focused + '" data-req-idx="' + idx + '">' +
                '<i class="fas ' + req.icon + '"></i>' +
                '<span>' + escapeHtml(label) + '</span>' +
                '</button>';
        }).join('');

        gridEl.querySelectorAll('button[data-req-idx]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                state.serviceIndex = Number(btn.getAttribute('data-req-idx') || '0') || 0;
                updateServiceFocus();
                submitGuestServiceRequest();
            });
        });

        loadRecentRoomRequests();
    }

    function updateServiceFocus() {
        var gridEl = $('servicesGrid');
        if (!gridEl) return;
        gridEl.querySelectorAll('.service-option').forEach(function (el, idx) {
            el.classList.toggle('is-focused', idx === state.serviceIndex);
        });
    }

    function openServicesModal() {
        var modal = $('servicesModal');
        if (!modal) return;
        openOverlay('services');
        state.serviceIndex = 0;
        renderServicesModal();
        modal.style.display = 'flex';
    }

    async function submitGuestServiceRequest() {
        var d = i18n.dict();
        var statusEl = $('servicesStatus');
        if (!cfg.ROOM) {
            if (statusEl) {
                statusEl.className = 'service-status is-error';
                statusEl.innerText = d.servicesNoteNoRoom;
            }
            return;
        }
        var req = cfg.GUEST_REQUEST_TYPES[state.serviceIndex];
        if (!req) return;
        if (statusEl) {
            statusEl.className = 'service-status';
            statusEl.innerText = d.servicesSending;
        }

        var res = await db.insertGuestRequest(cfg.ROOM, req.ar, {
            pin: cfg.PIN_PARAM || state.roomPin,
            deviceId: utils.getScreenDeviceId(cfg.IS_SIMULATOR ? 'sim' : 'web')
        });
        if (res && res.error) {
            if (statusEl) {
                statusEl.className = 'service-status is-error';
                statusEl.innerText = d.servicesErrorPrefix + (res.error.message || '');
            }
            return;
        }
        if (statusEl) {
            statusEl.className = 'service-status';
            statusEl.innerText = d.servicesSent;
        }
        enqueueToast(d.servicesSent);
        loadRecentRoomRequests();
        global.setTimeout(function () {
            if (state.activeOverlay === 'services') closeAllOverlays();
        }, 1200);
    }

    /* --- Shared QR Renderer for Modals --- */
    function populateMobileQr(qrEl, labelEl, linkEl, labelText) {
        var roomTag = cfg.ROOM || '101';
        var mobileUrl = utils.buildGuestMobileUrl(roomTag, state.roomPin);
        if (qrEl) utils.renderQrInto(qrEl, mobileUrl);
        if (labelEl) labelEl.innerText = labelText;
        if (linkEl) {
            if (!global.TVIP) {
                linkEl.style.display = 'inline-flex';
                linkEl.href = mobileUrl;
                linkEl.removeAttribute('tabindex');
                linkEl.innerText = i18n.dict().castPreviewMobileBtn;
            } else if (linkEl.id === 'castPreviewLink') {
                linkEl.style.display = 'inline-flex';
                linkEl.removeAttribute('href');
                linkEl.setAttribute('tabindex', '-1');
                linkEl.innerText = mobileUrl.replace(/^https?:\/\//i, '');
            } else {
                linkEl.style.display = 'none';
            }
        }
    }

    /* --- Screen Cast & HDMI Modal --- */
    function launchCastReceiver() {
        if (!global.TVIP) {
            enqueueToast(i18n.dict().castReceiverPreviewToast);
            return;
        }
        var pkgs = (cfg.CAST_RECEIVER_PACKAGES || []).join(',');
        closeAllOverlays();
        global.location.href = 'tvip://launch?pkg=' + encodeURIComponent(pkgs);
    }

    function renderCastModal() {
        var d = i18n.dict();
        var titleEl = $('castModalTitle');
        var tabsEl = $('castTabs');
        var stepsEl = $('castSteps');
        var webrtcStatusBox = $('castWebrtcStatusBox');
        var webrtcStatusTxt = $('castWebrtcStatusText');
        var launchBtn = $('castLaunchReceiverBtn');
        var pinLabelEl = $('castPinLabel');
        var pinValEl = $('castPinValue');
        var deviceEl = $('castDeviceName');
        var pinNoteEl = $('castPinNote');

        if (titleEl) titleEl.innerHTML = '<i class="fas fa-laptop"></i><span>' + escapeHtml(d.castModalTitle) + '</span>';

        if (tabsEl) {
            tabsEl.innerHTML = CAST_TABS.map(function (tabKey, idx) {
                var active = idx === state.castTabIndex ? ' active is-focused' : '';
                var icon = CAST_TAB_ICONS[tabKey] || 'fa-laptop';
                return '<button type="button" class="modal-tab' + active + '" data-cast-tab="' + idx + '">' +
                    '<i class="fas ' + icon + '"></i><span>' + escapeHtml(d.castTabs[tabKey]) + '</span></button>';
            }).join('');

            tabsEl.querySelectorAll('button[data-cast-tab]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    state.castTabIndex = Number(btn.getAttribute('data-cast-tab') || '0') || 0;
                    renderCastModal();
                });
            });
        }

        var activeKey = CAST_TABS[state.castTabIndex] || 'webrtc';
        var steps = d.castSteps[activeKey] || [];
        if (stepsEl) {
            stepsEl.innerHTML = steps.map(function (s, i) {
                return '<div class="cast-step">' +
                    '<span class="cast-step-num">' + (i + 1) + '</span>' +
                    '<span>' + escapeHtml(s) + '</span>' +
                    '</div>';
            }).join('');
        }

        if (webrtcStatusBox && webrtcStatusTxt) {
            if (activeKey === 'webrtc' || activeKey === 'media') {
                webrtcStatusBox.style.display = 'flex';
                webrtcStatusTxt.innerText = activeKey === 'media' ? d.castMediaWaiting : d.castWebrtcWaiting;
            } else {
                webrtcStatusBox.style.display = 'none';
            }
        }

        if (launchBtn) {
            if (activeKey === 'airplay') {
                launchBtn.style.display = 'inline-flex';
                launchBtn.innerHTML = '<i class="fas fa-external-link-alt"></i><span>' + escapeHtml(d.castLaunchReceiverBtn) + '</span>';
            } else {
                launchBtn.style.display = 'none';
            }
        }

        var roomTag = cfg.ROOM || '101';
        if (pinLabelEl) pinLabelEl.innerText = d.castPinLabel;
        if (pinValEl) pinValEl.innerText = state.roomPin;
        if (deviceEl) deviceEl.innerText = d.castDeviceLabel + ' Masaken Room ' + roomTag;
        if (pinNoteEl) pinNoteEl.innerText = d.castPinNote;

        populateMobileQr($('castQrBox'), $('castQrTitle'), $('castPreviewLink'), d.castQrScanTitle);
    }

    function openCastModal() {
        var modal = $('castModal');
        if (!modal) return;
        openOverlay('cast');
        state.castTabIndex = 0;
        renderCastModal();
        modal.style.display = 'flex';
    }

    /* --- Hotel Guide & Wi-Fi Modal --- */
    function renderGuideModal() {
        var d = i18n.dict();
        var h = state.hotel;
        var titleEl = $('guideModalTitle');
        var gridEl = $('guideGrid');
        if (titleEl) titleEl.innerHTML = '<i class="fas fa-hotel"></i><span>' + escapeHtml(d.guideModalTitle) + '</span>';
        if (gridEl) {
            var cards = [
                { icon: 'fa-wifi', label: d.guideLabels.wifiName, val: h.wifiName },
                { icon: 'fa-key', label: d.guideLabels.wifiPass, val: h.wifiPass },
                { icon: 'fa-phone', label: d.guideLabels.reception, val: h.receptionExt },
                { icon: 'fa-utensils', label: d.guideLabels.breakfast, val: h.breakfastHours },
                { icon: 'fa-clock', label: d.guideLabels.checkout, val: h.checkoutTime },
                { icon: 'fa-map-marker-alt', label: d.guideLabels.address, val: d.cityLabel }
            ];

            gridEl.innerHTML = cards.map(function (c) {
                return '<div class="guide-card">' +
                    '<div class="guide-card-label"><i class="fas ' + c.icon + '"></i><span>' + escapeHtml(c.label) + '</span></div>' +
                    '<div class="guide-card-val">' + escapeHtml(c.val) + '</div>' +
                    '</div>';
            }).join('');
        }

        populateMobileQr($('guideQrBox'), $('guideQrTitle'), $('guidePreviewLink'), d.guideQrLabel);
    }

    function openGuideModal() {
        var modal = $('guideModal');
        if (!modal) return;
        openOverlay('guide');
        renderGuideModal();
        modal.style.display = 'flex';
    }

    /* --- Dock Activation --- */
    function activateDockItem(id) {
        if (id === 'tv') {
            if (global.TVIP && typeof global.TVIP.openLiveTv === 'function') {
                global.TVIP.openLiveTv();
            } else if (global.TVIP) {
                global.location.href = 'tvip://tv';
            } else {
                openWebLiveTv();
            }
            return;
        }
        if (id === 'apps') { openAppsMenu(); return; }
        if (id === 'services') { openServicesModal(); return; }
        if (id === 'cast') { openCastModal(); return; }
        if (id === 'guide') { openGuideModal(); return; }
        if (id === 'lang') {
            state.manualLangOverride = true;
            i18n.toggleLang();
            applyLanguageToDom();
        }
    }

    /* --- DPAD Remote Keyboard Handling --- */
    function isOkKey(e) {
        var kc = e.keyCode || e.which || 0;
        return e.key === 'Enter' || e.key === 'OK' || e.key === 'Select' || e.code === 'Enter' || kc === 23 || kc === 66;
    }
    function isBackKey(e) {
        var kc = e.keyCode || e.which || 0;
        return e.key === 'Backspace' || e.key === 'Escape' || kc === 4 || kc === 111;
    }
    function isUpKey(e) {
        var kc = e.keyCode || e.which || 0;
        return e.key === 'ArrowUp' || kc === 19 || kc === 38;
    }
    function isDownKey(e) {
        var kc = e.keyCode || e.which || 0;
        return e.key === 'ArrowDown' || kc === 20 || kc === 40;
    }
    function isLeftKey(e) {
        var kc = e.keyCode || e.which || 0;
        return e.key === 'ArrowLeft' || kc === 21 || kc === 37;
    }
    function isRightKey(e) {
        var kc = e.keyCode || e.which || 0;
        return e.key === 'ArrowRight' || kc === 22 || kc === 39;
    }

    function handleOverlayKey(e) {
        if (isBackKey(e)) {
            e.preventDefault();
            closeAllOverlays();
            return true;
        }

        if (state.activeOverlay === 'apps') {
            if (isLeftKey(e)) { e.preventDefault(); closeAllOverlays(); return true; }
            if (isUpKey(e)) {
                e.preventDefault();
                state.appsIndex = Math.max(0, state.appsIndex - 1);
                renderAppsList();
                return true;
            }
            if (isDownKey(e)) {
                e.preventDefault();
                state.appsIndex = Math.min(cfg.ENTERTAINMENT_APPS.length - 1, state.appsIndex + 1);
                renderAppsList();
                return true;
            }
            if (isOkKey(e)) { e.preventDefault(); launchFocusedApp(); return true; }
            return true;
        }

        if (state.activeOverlay === 'services') {
            var total = cfg.GUEST_REQUEST_TYPES.length;
            var rtl = i18n.getLang() === 'ar';
            if (isUpKey(e)) {
                e.preventDefault();
                state.serviceIndex = Math.max(0, state.serviceIndex - 2);
                updateServiceFocus();
                return true;
            }
            if (isDownKey(e)) {
                e.preventDefault();
                state.serviceIndex = Math.min(total - 1, state.serviceIndex + 2);
                updateServiceFocus();
                return true;
            }
            if (isLeftKey(e) || isRightKey(e)) {
                e.preventDefault();
                var delta = (isLeftKey(e) ? 1 : -1) * (rtl ? 1 : -1);
                state.serviceIndex = (state.serviceIndex + delta + total) % total;
                updateServiceFocus();
                return true;
            }
            if (isOkKey(e)) { e.preventDefault(); submitGuestServiceRequest(); return true; }
            return true;
        }

        if (state.activeOverlay === 'cast') {
            var rtlCast = i18n.getLang() === 'ar';
            if (isLeftKey(e) || isRightKey(e)) {
                e.preventDefault();
                var step = (isLeftKey(e) ? 1 : -1) * (rtlCast ? 1 : -1);
                state.castTabIndex = (state.castTabIndex + step + CAST_TABS.length) % CAST_TABS.length;
                renderCastModal();
                return true;
            }
            if (isOkKey(e)) {
                var activeTab = CAST_TABS[state.castTabIndex];
                if (activeTab === 'airplay') {
                    e.preventDefault();
                    launchCastReceiver();
                    return true;
                }
            }
            return true;
        }

        if (state.activeOverlay === 'guide') {
            if (isOkKey(e)) { e.preventDefault(); closeAllOverlays(); return true; }
            return true;
        }

        return false;
    }

    function bindEvents() {
        global.addEventListener('resize', applyStageScale);

        var heroWatchBtn = $('heroWatchBtn');
        if (heroWatchBtn) heroWatchBtn.addEventListener('click', function () { activateDockItem('tv'); });

        var heroServicesBtn = $('heroServicesBtn');
        if (heroServicesBtn) heroServicesBtn.addEventListener('click', function () { activateDockItem('services'); });

        var launchBtn = $('castLaunchReceiverBtn');
        if (launchBtn) launchBtn.addEventListener('click', launchCastReceiver);

        var stopTvBtn = $('webrtcStopTvBtn');
        if (stopTvBtn) stopTvBtn.addEventListener('click', stopActiveCastFromTv);

        document.querySelectorAll('[data-close-modal]').forEach(function (btn) {
            btn.addEventListener('click', closeAllOverlays);
        });

        ['servicesModal', 'castModal', 'guideModal'].forEach(function (id) {
            var el = $(id);
            if (el) {
                el.addEventListener('click', function (e) {
                    if (e.target === el) closeAllOverlays();
                });
            }
        });

        global.document.addEventListener('keydown', function (e) {
            if (cfg.IS_ADMIN || cfg.IS_RECEPTION || cfg.IS_GUEST_MOBILE) return;
            if (state.webrtcStreaming) {
                if (isBackKey(e) || isOkKey(e)) {
                    e.preventDefault();
                    stopActiveCastFromTv();
                }
                return;
            }
            if (state.activeOverlay && handleOverlayKey(e)) return;

            var rtl = i18n.getLang() === 'ar';
            if (isLeftKey(e) || isRightKey(e)) {
                e.preventDefault();
                var delta = (isLeftKey(e) ? 1 : -1) * (rtl ? 1 : -1);
                state.dockIndex = (state.dockIndex + delta + DOCK_IDS.length) % DOCK_IDS.length;
                updateDockFocus();
                return;
            }

            if (isUpKey(e)) {
                e.preventDefault();
                openServicesModal();
                return;
            }

            if (isDownKey(e)) {
                if (!global.TVIP) {
                    e.preventDefault();
                    openWebLiveTv();
                }
                return;
            }

            if (isOkKey(e)) {
                e.preventDefault();
                activateDockItem(DOCK_IDS[state.dockIndex]);
            }
        });
    }

    function executeRemoteCommands(commands) {
        if (!Array.isArray(commands)) return;
        commands.forEach(function (item) {
            var cmd = item && item.command ? String(item.command) : '';
            if (cmd === 'reload') {
                if (global.TVIP && typeof global.TVIP.reloadPortal === 'function') global.TVIP.reloadPortal();
                else global.location.reload();
            } else if (cmd === 'open_tv') {
                if (global.TVIP && typeof global.TVIP.openLiveTv === 'function') global.TVIP.openLiveTv();
                else openWebLiveTv();
            } else if (cmd === 'open_portal') {
                if (state.webrtcStreaming) stopActiveCastFromTv();
                closeAllOverlays();
            } else if (cmd === 'stop_cast') {
                if (state.webrtcStreaming) stopActiveCastFromTv();
            } else if (cmd === 'update_apk') {
                if (global.TVIP && typeof global.TVIP.installAppUpdate === 'function') global.TVIP.installAppUpdate();
            }
        });
    }

    async function sendWebScreenHeartbeat() {
        if (cfg.IS_ADMIN || cfg.IS_RECEPTION || cfg.IS_GUEST_MOBILE || cfg.IS_LOBBY) return;
        if (!cfg.IS_SIMULATOR && !cfg.IS_WEB_TV && !cfg.ROOM) return;
        if (!db || !db.sendTvHeartbeat) return;
        try {
            if (global.TVIP && typeof global.TVIP.hasNativeMonitor === 'function' && global.TVIP.hasNativeMonitor()) {
                return;
            }
        } catch (e) {}
        var devId = utils.getScreenDeviceId(cfg.IS_SIMULATOR ? 'sim' : 'web');
        var st = 'portal';
        if (state.webrtcStreaming) {
            if (state.castMode === 'live_tv') st = 'live_tv';
            else if (state.castMode === 'media') st = 'cast_media';
            else st = 'cast_webrtc';
        }
        var platformTag = cfg.IS_SIMULATOR ? 'simulator' : (global.TVIP ? 'android_tv' : 'web_tv');
        var res = await db.sendTvHeartbeat({
            room: cfg.ROOM || '',
            mode: 'room',
            screen_state: st,
            app_version: cfg.IS_SIMULATOR ? 'sim' : 'web',
            platform: platformTag,
            device_id: devId
        });
        if (res && Array.isArray(res.commands) && res.commands.length > 0) {
            executeRemoteCommands(res.commands);
        }
    }

    TVApp.portal = {
        init: function () {
            i18n.setLang(i18n.getLang());
            applyStageScale();
            TVApp.widgets.init();
            applyLanguageToDom();
            setDpadDownBlocked(false);
            bindEvents();
            global.addEventListener('message', function (ev) {
                var d = ev && ev.data;
                if (!d || d.type !== 'tvip-sim-key') return;
                var evObj = new global.KeyboardEvent('keydown', {
                    key: d.key || '',
                    keyCode: d.keyCode || 0,
                    which: d.keyCode || 0,
                    bubbles: true,
                    cancelable: true
                });
                global.document.dispatchEvent(evObj);
            });

            fetchHotelSettings();
            Promise.resolve(sendWebScreenHeartbeat())
                .catch(function () {})
                .finally(function () {
                    fetchGuest().finally(function () {
                        syncWebrtcReceiver();
                    });
                });
            global.setInterval(fetchGuest, 10000);
            global.setInterval(sendWebScreenHeartbeat, 14000);
            global.setInterval(fetchHotelSettings, 120000);
            global.setTimeout(pollNotificationsOnce, 3000);
            global.setInterval(pollNotificationsOnce, 20000);
        },
        handleNativeBack: function () {
            if (state.webrtcStreaming) {
                stopActiveCastFromTv();
                return true;
            }
            if (state.activeOverlay) {
                closeAllOverlays();
                return true;
            }
            return false;
        },
        stopActiveCast: stopActiveCastFromTv,
        getScreenState: function () {
            if (state.webrtcStreaming) return state.castMode === 'media' ? 'cast_media' : 'cast_webrtc';
            return 'portal';
        },
        enqueueToast: enqueueToast
    };
})(window);
