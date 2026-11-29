/**
 * initChat – bootstraps a WebSocket connection for a chat window.
 *
 * Primary path  : WebSocket (real-time, no polling)
 * Fallback path : HTTP fetch polling every 3 s (used when WS is unavailable
 *                 or after an unexpected disconnect while waiting to reconnect)
 *
 * Tap / click chat images for fullscreen preview (setupChatImageLightbox).
 *
 * @param {number} chatId           - Database id of the current chat
 * @param {string} chatType         - 'direct' or 'group'
 * @param {number} currentUserId    - Logged-in user's id
 * @param {string} wsUrl            - WebSocket URL  (wss://…/ws/chat/direct/<id>/)
 * @param {string} fallbackSendUrl  - HTTP POST URL used when WS is not open
 * @param {string} fallbackPollUrl  - HTTP GET URL used to catch missed messages
 * @param {string} editBaseUrl      - HTTP POST URL prefix for editing messages (ends with /)
 * @param {string} deleteUrlTemplate - HTTP POST URL for deleting message 0 (…/message/0/delete/)
 */

var _chatImageLightboxInst = null;

/** Singleton fullscreen overlay; binds each #chat-window once. */
function ensureChatImageLightboxDom() {
    if (_chatImageLightboxInst) return _chatImageLightboxInst;

    const lb = document.createElement('div');
    lb.id = 'chat-image-lightbox';
    lb.className = 'chat-image-lightbox';
    lb.setAttribute('role', 'dialog');
    lb.setAttribute('aria-modal', 'true');
    lb.setAttribute('aria-hidden', 'true');

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'chat-image-lightbox-close';
    closeBtn.setAttribute('aria-label', 'Schließen');
    closeBtn.textContent = '\u00d7';

    const fullImg = document.createElement('img');
    fullImg.className = 'chat-image-lightbox-img';
    fullImg.alt = '';

    lb.appendChild(closeBtn);
    lb.appendChild(fullImg);
    document.body.appendChild(lb);

    function onDocKeyDown(e) {
        if (e.key === 'Escape') {
            closeLightbox();
        }
    }

    function closeLightbox() {
        lb.classList.remove('is-open');
        lb.setAttribute('aria-hidden', 'true');
        fullImg.removeAttribute('src');
        document.body.style.overflow = '';
        document.removeEventListener('keydown', onDocKeyDown);
    }

    function openLightbox(src) {
        if (!src) return;
        fullImg.src = src;
        lb.classList.add('is-open');
        lb.setAttribute('aria-hidden', 'false');
        document.body.style.overflow = 'hidden';
        document.addEventListener('keydown', onDocKeyDown);
        closeBtn.focus();
    }

    closeBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        closeLightbox();
    });

    lb.addEventListener('click', function (e) {
        if (e.target === lb) {
            closeLightbox();
        }
    });

    fullImg.addEventListener('click', function (e) {
        e.stopPropagation();
    });

    _chatImageLightboxInst = { openLightbox: openLightbox, closeLightbox: closeLightbox };
    return _chatImageLightboxInst;
}

function setupChatImageLightbox(chatWindow) {
    if (!chatWindow || chatWindow.dataset.chatImageLightboxBound === '1') return;
    chatWindow.dataset.chatImageLightboxBound = '1';

    const api = ensureChatImageLightboxDom();

    chatWindow.addEventListener('click', function (e) {
        const t = e.target;
        if (t && t.tagName === 'IMG' && t.classList.contains('chat-bubble-image')) {
            e.preventDefault();
            api.openLightbox(t.currentSrc || t.src);
        }
    });

    chatWindow.addEventListener('keydown', function (e) {
        if (e.key !== 'Enter' && e.key !== ' ') return;
        const t = e.target;
        if (t && t.tagName === 'IMG' && t.classList.contains('chat-bubble-image')) {
            e.preventDefault();
            api.openLightbox(t.currentSrc || t.src);
        }
    });
}

function initChat(chatId, chatType, currentUserId, wsUrl, fallbackSendUrl, fallbackPollUrl, editBaseUrl, deleteUrlTemplate) {
    const window_ = document.getElementById('chat-window');
    if (!window_) {
        return;
    }
    const form    = document.getElementById('chat-form');
    const messageField = form ? form.querySelector('[name="message"]') : null;
    const csrf    = form ? form.querySelector('[name=csrfmiddlewaretoken]').value : '';
    const imageInput = document.getElementById('image-input');
    const imagePreview = document.getElementById('image-preview');
    const imageAttachBtn = document.getElementById('image-attach-btn');
    const chatInputBar = document.querySelector('.chat-input-bar');

    let editingMessageId = null;
    let editModeBar = null;
    let previewObjectUrl = null;

    function showEditModeBar() {
        if (editModeBar) return;
        editModeBar = document.createElement('div');
        editModeBar.id = 'chat-edit-mode-bar';
        editModeBar.className = 'chat-edit-mode-bar';
        const label = createEl('span');
        label.append(createEl('i', 'bi bi-pencil-square me-1'), 'Nachricht bearbeiten');
        const cancelBtn = createEl('button', 'btn btn-sm btn-outline-secondary rounded-pill', 'Abbrechen');
        cancelBtn.type = 'button';
        cancelBtn.id = 'chat-edit-cancel-btn';
        editModeBar.append(label, cancelBtn);
        if (chatInputBar && chatInputBar.parentNode) {
            chatInputBar.parentNode.insertBefore(editModeBar, chatInputBar);
        }
        editModeBar.querySelector('#chat-edit-cancel-btn').addEventListener('click', cancelEditMode);
    }

    function hideEditModeBar() {
        if (editModeBar) {
            editModeBar.remove();
            editModeBar = null;
        }
    }

    function cancelEditMode() {
        editingMessageId = null;
        if (messageField) {
            messageField.value = '';
            autosizeChatMessageField(messageField);
        }
        hideEditModeBar();
        clearImageSelection();
    }

    function startEditMode(messageId, rawText) {
        editingMessageId = messageId;
        if (messageField) {
            messageField.value = rawText;
            autosizeChatMessageField(messageField);
            messageField.focus();
        }
        clearImageSelection();
        showEditModeBar();
    }

    function sendEditHttp(messageId, text, onSuccess, onError) {
        if (!editBaseUrl) {
            if (onError) onError();
            return;
        }
        return fetch(editBaseUrl + messageId + '/', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrf,
            },
            body: JSON.stringify({ message: text }),
        })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (!data.ok) {
                    if (onError) onError(data);
                    return;
                }
                if (onSuccess) onSuccess(data);
            })
            .catch(function () {
                if (onError) onError();
            });
    }

    function submitEdit(text) {
        const messageId = editingMessageId;
        if (!messageId || !text) return;

        const savedText = text;

        function onEditSuccess() {
            if (messageField) {
                messageField.value = '';
                autosizeChatMessageField(messageField);
            }
            updateMessageBubble(messageId, savedText);
            cancelEditMode();
        }

        function onEditError() {
            if (messageField) {
                messageField.value = savedText;
                autosizeChatMessageField(messageField);
            }
        }

        if (wsReady && ws) {
            ws.send(JSON.stringify({
                action: 'edit',
                message_id: messageId,
                message: savedText,
            }));
        } else {
            sendEditHttp(messageId, savedText, onEditSuccess, onEditError);
        }
    }

    function removeMessageBubble(messageId) {
        const wrapper = window_.querySelector(`[data-msg-id="${messageId}"]`);
        if (wrapper) wrapper.remove();
        if (editingMessageId === messageId) {
            if (messageField) {
                messageField.value = '';
                autosizeChatMessageField(messageField);
            }
            cancelEditMode();
        }
    }

    const deleteModalEl = document.getElementById('chatDeleteModal');
    // bootstrap.bundle is loaded after this script, so resolve the modal lazily.
    function getDeleteModal() {
        return deleteModalEl && window.bootstrap ? bootstrap.Modal.getOrCreateInstance(deleteModalEl) : null;
    }
    const deleteConfirmBtn = document.getElementById('chat-delete-confirm-btn');
    const deletePreview = document.getElementById('chat-delete-preview');
    const deleteError = document.getElementById('chat-delete-error');
    let pendingDeleteId = null;

    function setDeleteBusy(busy) {
        if (!deleteConfirmBtn) return;
        deleteConfirmBtn.disabled = busy;
        const spinner = deleteConfirmBtn.querySelector('.spinner-border');
        if (spinner) spinner.classList.toggle('d-none', !busy);
    }

    function showDeleteError(text) {
        if (!deleteError) return;
        deleteError.textContent = text || '';
        deleteError.classList.toggle('d-none', !text);
    }

    function fillDeletePreview(wrapper) {
        if (!deletePreview) return;
        const text = wrapper ? getMessageRawText(wrapper) : '';
        const file = wrapper ? wrapper.querySelector('.chat-bubble-file') : null;
        const fileInfo = file ? CHAT_DOCUMENT_TYPES[file.dataset.attachmentType || 'pdf'] : null;
        const img = wrapper ? wrapper.querySelector('img.chat-bubble-image') : null;

        const textEl = document.getElementById('chat-delete-text');
        const attachEl = document.getElementById('chat-delete-attachment');
        const thumb = document.getElementById('chat-delete-attachment-thumb');
        const icon = document.getElementById('chat-delete-attachment-icon');
        const label = document.getElementById('chat-delete-attachment-label');

        if (textEl) textEl.textContent = text || '';
        if (attachEl) {
            attachEl.classList.toggle('d-none', !file && !img);
            thumb.classList.toggle('d-none', !img);
            thumb.src = img ? img.src : '';
            icon.classList.toggle('d-none', !file);
            if (fileInfo) {
                icon.className = `bi ${fileInfo.icon}-fill chat-delete-attachment-icon chat-file-${fileInfo.type}`;
            }
            label.textContent = fileInfo
                ? (deleteModalEl.dataset[fileInfo.labelKey] || fileInfo.label + ' angehängt')
                : (deleteModalEl.dataset.labelImage || 'Bild angehängt');
        }
        deletePreview.classList.toggle('d-none', !text && !file && !img);
    }

    function deleteMessage(messageId) {
        const deleteModal = getDeleteModal();
        if (!deleteUrlTemplate || !deleteModal) return;
        pendingDeleteId = messageId;
        const wrapper = window_.querySelector(`[data-msg-id="${messageId}"]`);
        fillDeletePreview(wrapper);
        showDeleteError('');
        setDeleteBusy(false);
        deleteModal.show();
    }

    function confirmDelete() {
        const messageId = pendingDeleteId;
        if (!messageId) return;
        const url = deleteUrlTemplate.replace(/\/0\/delete\/$/, '/' + messageId + '/delete/');
        setDeleteBusy(true);
        showDeleteError('');
        fetch(url, {
            method: 'POST',
            headers: { 'X-CSRFToken': csrf },
        })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                setDeleteBusy(false);
                if (!data.ok) {
                    showDeleteError(data.error || 'Nachricht konnte nicht gelöscht werden.');
                    return;
                }
                removeMessageBubble(messageId);
                pendingDeleteId = null;
                getDeleteModal().hide();
            })
            .catch(function () {
                setDeleteBusy(false);
                showDeleteError('Netzwerkfehler – bitte erneut versuchen.');
            });
    }

    if (deleteConfirmBtn) {
        deleteConfirmBtn.addEventListener('click', confirmDelete);
    }

    function revokePreviewUrl() {
        if (previewObjectUrl) {
            URL.revokeObjectURL(previewObjectUrl);
            previewObjectUrl = null;
        }
    }

    function clearImageSelection() {
        revokePreviewUrl();
        if (imageInput) imageInput.value = '';
        if (imagePreview) {
            imagePreview.replaceChildren();
            imagePreview.style.display = 'none';
        }
    }

    function formatFileSize(bytes) {
        if (bytes < 1024) return bytes + ' B';
        if (bytes < 1024 * 1024) return Math.round(bytes / 1024) + ' KB';
        return (bytes / (1024 * 1024)).toFixed(1).replace('.', ',') + ' MB';
    }

    // Document attachments (shown as file card instead of an image).
    const CHAT_DOCUMENT_TYPES = {
        pdf: { type: 'pdf', icon: 'bi-file-earmark-pdf', label: 'PDF-Dokument', short: 'PDF', labelKey: 'labelPdf' },
        word: { type: 'word', icon: 'bi-file-earmark-word', label: 'Word-Dokument', short: 'Word', labelKey: 'labelWord' },
        excel: { type: 'excel', icon: 'bi-file-earmark-excel', label: 'Excel-Tabelle', short: 'Excel', labelKey: 'labelExcel' },
    };

    function documentTypeOfFile(f) {
        const name = f.name || '';
        if (f.type === 'application/pdf' || /\.pdf$/i.test(name)) return CHAT_DOCUMENT_TYPES.pdf;
        if (/\.docx?$/i.test(name)) return CHAT_DOCUMENT_TYPES.word;
        if (/\.xlsx?$/i.test(name)) return CHAT_DOCUMENT_TYPES.excel;
        return null;
    }

    function hasImageSelected() {
        return !!(imageInput && imageInput.files && imageInput.files.length > 0);
    }

    function clearAmpelReply() {
        document.getElementById('ampel-reply-preview')?.remove();
        const ampelInput = document.getElementById('answer-to-ampel-id');
        if (ampelInput) ampelInput.value = '';
    }

    function reloadChatWithoutAmpelId() {
        const url = new URL(window.location.href);
        url.searchParams.delete('ampel_id');
        const qs = url.searchParams.toString();
        window.location.replace(url.pathname + (qs ? `?${qs}` : '') + url.hash);
    }

    function finalizeAmpelReplySend() {
        reloadChatWithoutAmpelId();
    }

    function sendMessageHttp(payload, onSuccess, onError) {
        const isMultipart = payload instanceof FormData;
        const headers = { 'X-CSRFToken': csrf };
        if (!isMultipart) {
            headers['Content-Type'] = 'application/json';
        }
        return fetch(fallbackSendUrl, {
            method: 'POST',
            headers: headers,
            body: isMultipart ? payload : JSON.stringify(payload),
        })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (data.error) {
                    if (onError) onError(data);
                    return;
                }
                if (onSuccess) onSuccess(data);
            })
            .catch(function () {
                if (onError) onError();
            });
    }

    function getAnswerToAmpelId() {
        const ampelInput = document.getElementById('answer-to-ampel-id');
        return ampelInput && ampelInput.value ? ampelInput.value : null;
    }

    function buildSendPayload(text) {
        const payload = { message: text };
        const ampelId = getAnswerToAmpelId();
        if (ampelId) {
            payload.answer_to_ampel_id = ampelId;
        }
        return payload;
    }

    /** User deliberately scrolled up — stop fighting them during lazy image/layout shifts. */
    let userLeftChatBottom = false;

    function scrollToBottom() {
        window_.scrollTop = Math.max(0, window_.scrollHeight - window_.clientHeight);
    }

    // On entry, show the first unread message (below the divider) instead of the bottom.
    // Stays anchored through late image loads until the user scrolls themselves.
    const unreadDivider = window_.querySelector('.chat-unread-divider');
    let anchorToUnread = !!unreadDivider;

    function scrollToUnreadDivider() {
        const offset = unreadDivider.getBoundingClientRect().top - window_.getBoundingClientRect().top;
        window_.scrollTop = Math.max(0, window_.scrollTop + offset - 12);
    }

    function stopUnreadAnchor() {
        anchorToUnread = false;
    }

    ['wheel', 'touchstart', 'keydown', 'mousedown'].forEach(function (evt) {
        window_.addEventListener(evt, stopUnreadAnchor, { passive: true });
    });

    function syncBottomIfPinned() {
        if (anchorToUnread) {
            scrollToUnreadDivider();
            return;
        }
        if (!userLeftChatBottom) {
            scrollToBottom();
        }
    }

    window_.addEventListener(
        'scroll',
        function () {
            const gap = window_.scrollHeight - window_.scrollTop - window_.clientHeight;
            if (gap > 120) {
                userLeftChatBottom = true;
            }
        },
        { passive: true }
    );

    /**
     * After refresh, bubble images load async and grow scrollHeight. Re-align to bottom
     * until the user scrolls away (ResizeObserver + load + delayed ticks).
     */
    function bindStickyBottomForLateMedia() {
        syncBottomIfPinned();
        requestAnimationFrame(syncBottomIfPinned);
        requestAnimationFrame(function () {
            requestAnimationFrame(syncBottomIfPinned);
        });

        window.addEventListener('load', syncBottomIfPinned);

        window_.querySelectorAll('img.chat-bubble-image').forEach(function (img) {
            img.addEventListener('load', syncBottomIfPinned, { passive: true });
            img.addEventListener('error', syncBottomIfPinned, { passive: true });
        });

        if (typeof ResizeObserver !== 'undefined') {
            var ro = new ResizeObserver(function () {
                syncBottomIfPinned();
            });
            ro.observe(window_);
        }

        [0, 50, 150, 400, 1000].forEach(function (ms) {
            setTimeout(syncBottomIfPinned, ms);
        });
    }

    // Track the highest message id already on the page so the HTTP fallback
    // can request only messages we haven't seen yet.
    let lastId = 0;
    window_.querySelectorAll('[data-msg-id]').forEach(el => {
        const id = parseInt(el.dataset.msgId, 10);
        if (id > lastId) lastId = id;
    });

    bindStickyBottomForLateMedia();

    setupChatImageLightbox(window_);

    const CHAT_MESSAGE_MAX_ROWS = 10;

    if (imageAttachBtn && imageInput) {
        imageAttachBtn.addEventListener('click', function () {
            imageInput.click();
        });
    }

    if (imageInput && imagePreview) {
        imageInput.addEventListener('change', function () {
            revokePreviewUrl();
            imagePreview.replaceChildren();
            const f = imageInput.files && imageInput.files[0];
            if (!f) {
                imagePreview.style.display = 'none';
                return;
            }
            let previewEl;
            previewObjectUrl = URL.createObjectURL(f);
            const docType = documentTypeOfFile(f);
            if (docType) {
                // Card with icon, name and size; click opens a PDF in a new tab.
                if (docType.type === 'pdf') {
                    previewEl = document.createElement('a');
                    previewEl.href = previewObjectUrl;
                    previewEl.target = '_blank';
                    previewEl.rel = 'noopener';
                    previewEl.title = 'Vorschau öffnen';
                } else {
                    previewEl = document.createElement('span');
                }
                previewEl.className = 'chat-file-preview align-top';
                const icon = document.createElement('i');
                icon.className = `bi ${docType.icon}-fill chat-file-preview-icon chat-file-${docType.type}`;
                const info = document.createElement('span');
                info.className = 'chat-file-preview-info';
                const name = document.createElement('span');
                name.className = 'chat-file-preview-name';
                name.textContent = f.name;
                const meta = document.createElement('span');
                meta.className = 'chat-file-preview-meta';
                meta.textContent = docType.short + ' · ' + formatFileSize(f.size);
                info.appendChild(name);
                info.appendChild(meta);
                previewEl.appendChild(icon);
                previewEl.appendChild(info);
            } else {
                previewEl = document.createElement('img');
                previewEl.src = previewObjectUrl;
                previewEl.alt = '';
                previewEl.className = 'chat-image-preview-thumb';
            }
            const removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.className = 'btn btn-sm btn-outline-secondary ms-2 align-top';
            removeBtn.setAttribute('aria-label', 'Entfernen');
            removeBtn.textContent = '×';
            removeBtn.addEventListener('click', function () {
                clearImageSelection();
            });
            imagePreview.appendChild(previewEl);
            imagePreview.appendChild(removeBtn);
            imagePreview.style.display = '';
        });
    }

    function autosizeChatMessageField(textarea) {
        if (!textarea) return;
        const style = window.getComputedStyle(textarea);
        const fontSize = parseFloat(style.fontSize) || 16;
        let lineHeight = parseFloat(style.lineHeight);
        if (Number.isNaN(lineHeight) || style.lineHeight === 'normal') {
            lineHeight = fontSize * 1.2;
        }
        const padY = (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0);
        const maxH = lineHeight * CHAT_MESSAGE_MAX_ROWS + padY;

        textarea.style.height = 'auto';
        const scrollH = textarea.scrollHeight;
        const nextH = Math.min(scrollH, maxH);
        textarea.style.height = `${nextH}px`;
        textarea.style.overflowY = scrollH > maxH ? 'auto' : 'hidden';
    }

    // ── WebSocket ────────────────────────────────────────────────────────────
    let ws              = null;
    let wsReady         = false;   // true once the socket is open
    let reconnectDelay  = 1000;    // starts at 1 s, doubles on each failure
    let fallbackTimer   = null;    // HTTP poll interval, active only when WS is down

    function openWebSocket() {
        ws = new WebSocket(wsUrl);

        ws.onopen = function () {
            wsReady = true;
            reconnectDelay = 1000;   // reset back-off on successful connect
            stopFallbackPolling();
        };

        ws.onmessage = function (e) {
            const msg = JSON.parse(e.data);
            if (msg.action === 'edited') {
                updateMessageBubble(msg.id, msg.message);
                if (editingMessageId === msg.id) {
                    if (messageField) {
                        messageField.value = '';
                        autosizeChatMessageField(messageField);
                    }
                    cancelEditMode();
                }
                return;
            }
            if (msg.action === 'deleted') {
                removeMessageBubble(msg.id);
                return;
            }
            if (msg.action === 'read') {
                updateReadIndicator(msg.id, msg.is_read);
                return;
            }
            if (msg.id > lastId) {
                appendMessage(msg, msg.user_id === currentUserId);
                lastId = msg.id;
            }
        };

        ws.onclose = function (e) {
            wsReady = false;
            ws = null;

            if (e.code === 4001 || e.code === 4003) {
                // Auth or membership error – do not reconnect.
                console.warn('Chat WebSocket closed: auth/membership error', e.code);
                return;
            }

            // Unexpected close: start HTTP fallback and schedule reconnect.
            startFallbackPolling();
            setTimeout(openWebSocket, reconnectDelay);
            reconnectDelay = Math.min(reconnectDelay * 2, 30000);
        };

        ws.onerror = function () {
            // onclose fires right after onerror, so no extra handling needed.
        };
    }

    // ── HTTP fallback (used only when WS is down) ────────────────────────────
    function startFallbackPolling() {
        if (fallbackTimer) return;
        fallbackTimer = setInterval(pollFallback, 3000);
    }

    function stopFallbackPolling() {
        if (fallbackTimer) {
            clearInterval(fallbackTimer);
            fallbackTimer = null;
        }
    }

    function pollFallback() {
        fetch(`${fallbackPollUrl}?last_id=${lastId}`)
            .then(r => r.json())
            .then(data => {
                (data.messages || []).forEach(msg => {
                    if (msg.id > lastId) {
                        appendMessage(msg, msg.user_id === currentUserId);
                        lastId = msg.id;
                    }
                });
            })
            .catch(() => { /* silently ignore network errors */ });
    }

    // ── Send message ─────────────────────────────────────────────────────────
    if (form && messageField) {
        messageField.addEventListener('input', function () {
            autosizeChatMessageField(messageField);
        });
        autosizeChatMessageField(messageField);

        messageField.addEventListener('keydown', function (e) {
            if (e.key !== 'Enter') return;
            if (e.isComposing) return;
            if (!e.ctrlKey && !e.metaKey) return;
            e.preventDefault();
            form.requestSubmit();
        });

        form.addEventListener('submit', function (e) {
            e.preventDefault();
            const text = messageField.value.trim();
            const withImage = hasImageSelected();

            if (!text && !withImage) return;

            if (editingMessageId !== null) {
                if (!text) return;
                submitEdit(text);
                return;
            }

            if (withImage) {
                const fd = new FormData();
                fd.append('csrfmiddlewaretoken', csrf);
                fd.append('message', text);
                fd.append('image', imageInput.files[0]);
                const ampelId = getAnswerToAmpelId();
                if (ampelId) {
                    fd.append('answer_to_ampel_id', ampelId);
                }

                const savedText = text;
                const hadAmpelReply = !!ampelId;
                messageField.value = '';
                autosizeChatMessageField(messageField);
                messageField.focus();

                fetch(fallbackSendUrl, {
                    method: 'POST',
                    headers: { 'X-CSRFToken': csrf },
                    body: fd,
                })
                    .then(function (r) { return r.json(); })
                    .then(function (data) {
                        if (data.error) {
                            messageField.value = savedText;
                            autosizeChatMessageField(messageField);
                            alert(data.error);
                            return;
                        }
                        if (hadAmpelReply) {
                            finalizeAmpelReplySend();
                            return;
                        }
                        clearImageSelection();
                        if (!wsReady && data.id) {
                            appendMessage(data, true);
                            lastId = data.id;
                        }
                    })
                    .catch(function () {
                        messageField.value = savedText;
                        autosizeChatMessageField(messageField);
                    });
                return;
            }

            messageField.value = '';
            autosizeChatMessageField(messageField);
            messageField.focus();

            const hadAmpelReply = !!getAnswerToAmpelId();

            if (hadAmpelReply) {
                const savedText = text;
                sendMessageHttp(
                    buildSendPayload(text),
                    function () {
                        finalizeAmpelReplySend();
                    },
                    function () {
                        messageField.value = savedText;
                        autosizeChatMessageField(messageField);
                    }
                );
            } else if (wsReady) {
                // Send via WebSocket; the server broadcasts it back to all
                // clients including the sender, so no local render needed here.
                ws.send(JSON.stringify(buildSendPayload(text)));
            } else {
                // WebSocket not available – fall back to HTTP POST.
                sendMessageHttp(
                    buildSendPayload(text),
                    function (data) {
                        if (data.id) {
                            appendMessage(data, true);
                            lastId = data.id;
                        }
                    },
                    function () {
                        messageField.value = text;
                        autosizeChatMessageField(messageField);
                    }
                );
            }
        });
    }

    function ampelStatusClass(status) {
        if (status === 'G') return 'ampel_gruen';
        if (status === 'Y') return 'ampel_gelb';
        return 'ampel_rot';
    }

    // ── DOM helpers ───────────────────────────────────────────────────────────
    function getMessageRawText(wrapper) {
        if (wrapper.dataset.msgText !== undefined) {
            return wrapper.dataset.msgText;
        }
        const tpl = wrapper.querySelector('template.chat-msg-raw-text');
        if (tpl) return tpl.content.textContent;
        return '';
    }

    function setMessageRawText(wrapper, text) {
        wrapper.dataset.msgText = text;
        let tpl = wrapper.querySelector('template.chat-msg-raw-text');
        if (!tpl) {
            tpl = document.createElement('template');
            tpl.className = 'chat-msg-raw-text';
            wrapper.insertBefore(tpl, wrapper.firstChild);
        }
        tpl.textContent = text;
    }

    function updateMessageBubble(messageId, newText) {
        const wrapper = window_.querySelector(`[data-msg-id="${messageId}"]`);
        if (!wrapper) return;

        setMessageRawText(wrapper, newText);
        const bubble = wrapper.querySelector('.bubble');
        if (!bubble) return;

        let textEl = bubble.querySelector('p');
        if (newText) {
            if (!textEl) {
                textEl = document.createElement('p');
                bubble.appendChild(textEl);
            }
            textEl.replaceChildren(formatMessageBody(newText));
        } else if (textEl) {
            textEl.remove();
        }

        const meta = wrapper.querySelector('.bubble-meta');
        if (meta && !meta.querySelector('.chat-edited-badge')) {
            const badge = document.createElement('span');
            badge.className = 'chat-edited-badge';
            badge.textContent = '(bearbeitet)';
            const editBtn = meta.querySelector('.chat-edit-btn');
            if (editBtn) {
                meta.insertBefore(badge, editBtn);
            } else {
                meta.appendChild(badge);
            }
        }
    }

    function readIndicator(isRead) {
        const indicator = createEl('span', 'chat-read-indicator ms-1');
        indicator.title = isRead ? 'Gelesen' : 'Gesendet';
        indicator.append(createEl('i', `bi ${isRead ? 'bi-eye' : 'bi-envelope'}`));
        return indicator;
    }

    function messageActionButton(className, msgId, title, icon) {
        const btn = createEl('button', `${className} btn btn-link btn-sm p-0 ms-1`);
        btn.type = 'button';
        btn.dataset.msgId = msgId;
        btn.title = title;
        btn.append(createEl('i', `bi ${icon}`));
        return btn;
    }

    function updateReadIndicator(messageId, isRead) {
        const wrapper = window_.querySelector(`[data-msg-id="${messageId}"]`);
        if (!wrapper || !wrapper.classList.contains('align-items-end')) return;
        const meta = wrapper.querySelector('.bubble-meta');
        if (!meta) return;
        meta.querySelector('.chat-read-indicator')?.remove();
        if (chatType === 'direct') meta.append(readIndicator(isRead));
    }

    function appendMessage(msg, isOwn) {
        const placeholder = window_.querySelector('.text-center.text-muted');
        if (placeholder) placeholder.remove();

        const wrapper = document.createElement('div');
        wrapper.className = 'd-flex flex-column ' + (isOwn ? 'align-items-end' : 'align-items-start');
        if (msg.id) wrapper.dataset.msgId = msg.id;
        if (isOwn && msg.message) {
            wrapper.dataset.msgText = msg.message;
        }

        const bubble = createEl('div', `bubble ${isOwn ? 'bubble-own' : 'bubble-other'}`);
        if (!isOwn && chatType === 'group') {
            bubble.append(createEl('small', 'text-muted', msg.user), document.createElement('br'));
        }
        if (msg.ampel) {
            const quote = createEl('div', 'ampel-reply-quote mb-1');
            const row = createEl('div', 'd-flex align-items-center gap-2');
            row.append(
                createEl('div', `ampel-dot ${ampelStatusClass(msg.ampel.status)}`),
                createEl('span', 'small text-muted fst-italic', (msg.ampel.comment || '').substring(0, 80)),
            );
            quote.append(createEl('div', 'ampel-reply-label small text-muted mb-1', 'Antwort auf Ampelmeldung'), row);
            bubble.append(quote);
        }
        const docType = CHAT_DOCUMENT_TYPES[msg.attachment_type];
        if (msg.image_url && docType) {
            const file = createEl('div', 'chat-bubble-file');
            file.dataset.attachmentType = docType.type;
            // Word/Excel are always served as download; only PDFs open in a new tab.
            const open = createEl('a', 'chat-bubble-file-open');
            if (docType.type === 'pdf') {
                open.href = msg.image_url;
                open.target = '_blank';
                open.rel = 'noopener';
            } else {
                open.href = `${msg.image_url}?download=1`;
            }
            open.append(createEl('i', `bi ${docType.icon}`), createEl('span', '', docType.label));
            const download = createEl('a', 'chat-bubble-file-download');
            download.href = `${msg.image_url}?download=1`;
            download.title = 'Herunterladen';
            download.setAttribute('aria-label', 'Herunterladen');
            download.append(createEl('i', 'bi bi-download'));
            file.append(open, download);
            bubble.append(file);
        } else if (msg.image_url) {
            const img = createEl('img', 'chat-bubble-image');
            img.src = msg.image_url;
            img.alt = '';
            img.setAttribute('role', 'button');
            img.tabIndex = 0;
            img.setAttribute('aria-label', 'Bild vergrößern');
            bubble.append(img);
        }
        if (msg.message) {
            const textEl = document.createElement('p');
            textEl.append(formatMessageBody(msg.message));
            bubble.append(textEl);
        }

        const meta = createEl('div', `bubble-meta ${isOwn ? 'text-end me-1' : 'ms-1'}`, msg.created_at);
        if (msg.is_edited) {
            meta.append(createEl('span', 'chat-edited-badge', '(bearbeitet)'));
        }
        if (isOwn && chatType === 'direct') {
            meta.append(readIndicator(!!msg.is_read));
        }
        if (isOwn && msg.id && msg.can_edit) {
            meta.append(messageActionButton('chat-edit-btn', msg.id, 'Bearbeiten', 'bi-pencil-square'));
        }
        if (isOwn && msg.id && msg.can_delete) {
            meta.append(messageActionButton('chat-delete-btn', msg.id, 'Löschen', 'bi-trash'));
        }

        wrapper.append(bubble, meta);
        if (isOwn && msg.message) {
            const rawTpl = document.createElement('template');
            rawTpl.className = 'chat-msg-raw-text';
            rawTpl.textContent = msg.message;
            wrapper.insertBefore(rawTpl, wrapper.firstChild);
        }
        window_.appendChild(wrapper);
        anchorToUnread = false;
        userLeftChatBottom = false;
        scrollToBottom();
    }

    window_.addEventListener('click', function (e) {
        const deleteBtn = e.target.closest('.chat-delete-btn');
        if (deleteBtn) {
            e.preventDefault();
            deleteMessage(parseInt(deleteBtn.dataset.msgId, 10));
            return;
        }
        const editBtn = e.target.closest('.chat-edit-btn');
        if (!editBtn) return;
        e.preventDefault();
        const messageId = parseInt(editBtn.dataset.msgId, 10);
        const wrapper = window_.querySelector(`[data-msg-id="${messageId}"]`);
        if (!wrapper) return;
        const rawText = getMessageRawText(wrapper);
        startEditMode(messageId, rawText);
    });

    /** Create an element; text goes through textContent and is never parsed as HTML. */
    function createEl(tag, className = '', text = undefined) {
        const el = document.createElement(tag);
        if (className) el.className = className;
        if (text !== undefined && text !== null) el.textContent = text;
        return el;
    }

    // Phone numbers (+ and 10–15 digits, spaces/()/- allowed between the digits),
    // http(s) URLs, bare www. URLs and e-mail addresses, as in the Django
    // format_text_with_link filter. One pass, left to right: a match is never
    // searched again, so e.g. digits inside a URL do not become a phone link.
    const LINK_PATTERN = /(\+\d(?:[\s()\-]*\d){9,14})|(https?:\/\/\S+)|((?<![/\w])www\.\S+)|(\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b)/gi;

    function createLink(match) {
        const [text, phone, httpUrl, wwwUrl, email] = match;
        const link = createEl('a', 'text-decoration-underline text-body', text);
        let external = false;
        if (phone) {
            link.href = 'tel:' + phone.replace(/[\s()\-]/g, '');
        } else if (httpUrl) {
            // Check if it's an internal domain (use domainHost if available, else default)
            const domain = (typeof domainHost !== 'undefined') ? domainHost : 'volunteer.solutions';
            link.href = httpUrl;
            external = !httpUrl.includes(domain);
        } else if (wwwUrl) {
            link.href = 'https://' + wwwUrl;
            external = !wwwUrl.includes('volunteer.solutions');
        } else {
            link.href = 'mailto:' + email;
        }
        if (external) {
            link.target = '_blank';
            link.rel = 'noopener';
        }
        return link;
    }

    /**
     * Message text as DOM nodes: text nodes, links (see LINK_PATTERN) and <br>
     * for line breaks (matches Django linebreaksbr + format_text_with_link).
     */
    function formatMessageBody(str) {
        const fragment = document.createDocumentFragment();
        String(str).split(/\r\n|\r|\n/).forEach((line, i) => {
            if (i > 0) fragment.append(document.createElement('br'));
            let last = 0;
            for (const match of line.matchAll(LINK_PATTERN)) {
                fragment.append(line.slice(last, match.index), createLink(match));
                last = match.index + match[0].length;
            }
            fragment.append(line.slice(last));
        });
        return fragment;
    }

    // Start the WebSocket connection.
    openWebSocket();
}
