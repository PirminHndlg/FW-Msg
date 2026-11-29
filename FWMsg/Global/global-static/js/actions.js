/**
 * Declarative event handling instead of inline handlers (onclick="…").
 *
 * The Content Security Policy blocks inline handlers (no 'unsafe-inline' in
 * script-src), so templates mark elements with data attributes and the
 * listeners below (on document, so they also cover elements added later)
 * do the work:
 *
 *   data-action="fn"              click: calls the global function fn; dotted
 *                                 names such as "history.back" are looked up
 *                                 starting at window
 *   data-action-change="fn"       the same for the change event
 *   data-action-input="fn"        the same for the input event
 *   data-args='[1, "text"]'       arguments as a JSON array; {"$": "this"}
 *                                 stands for the element, {"$": "event"} for
 *                                 the event. Without data-args: fn(element, event)
 *   data-prevent-default          click: event.preventDefault() before the call
 *   data-stop-propagation         click: data-action of ancestors is not run
 *   data-confirm="Text"           links/buttons (click) and forms (submit) only
 *                                 go on if confirm(Text) is accepted
 *   data-navigate-on-change       select: opens the selected value (a URL)
 *   data-submit-on-change         input/select: submits its form on change
 *   data-click-target="#id"       click: clicks that element (e.g. a hidden file input)
 *   data-remove-closest=".card"   click: removes the closest matching ancestor
 *   data-check-all=".selector"    checkbox: sets all matching checkboxes on change
 *   data-fallback-src="url"       img: shows url instead if the image fails to load
 *   data-hide-on-error            img: gets the class d-none if it fails to load
 *
 * Must be loaded in <head> (not deferred) so that image errors are caught.
 */
(function () {
    'use strict';

    // Some pages include this file twice (header.html and a component).
    if (window.fwActionsLoaded) return;
    window.fwActionsLoaded = true;

    const CLICK_SELECTOR = '[data-action], [data-click-target], [data-remove-closest], [data-stop-propagation]';

    function resolve(name) {
        let owner = null;
        let value = window;
        for (const part of name.split('.')) {
            owner = value;
            value = value == null ? undefined : value[part];
        }
        return typeof value === 'function' ? { fn: value, owner } : null;
    }

    function actionArgs(el, event) {
        if (el.dataset.args === undefined) return [el, event];
        return JSON.parse(el.dataset.args).map(arg => {
            if (arg !== null && typeof arg === 'object' && !Array.isArray(arg) && '$' in arg) {
                if (arg.$ === 'this') return el;
                if (arg.$ === 'event') return event;
            }
            return arg;
        });
    }

    function callAction(el, name, event) {
        const target = resolve(name);
        if (!target) {
            console.error('data-action: unknown function', name);
            return;
        }
        target.fn.apply(target.owner, actionArgs(el, event));
    }

    // Confirmations run first (capture phase) and stop everything else when declined.
    document.addEventListener('click', function (event) {
        const el = event.target instanceof Element ? event.target.closest('[data-confirm]') : null;
        if (el && el.tagName !== 'FORM' && !window.confirm(el.dataset.confirm)) {
            event.preventDefault();
            event.stopImmediatePropagation();
        }
    }, true);

    document.addEventListener('submit', function (event) {
        const form = event.target;
        if (form.dataset && form.dataset.confirm !== undefined && !window.confirm(form.dataset.confirm)) {
            event.preventDefault();
            event.stopImmediatePropagation();
        }
    }, true);

    document.addEventListener('click', function (event) {
        if (!(event.target instanceof Element)) return;
        let el = event.target.closest(CLICK_SELECTOR);
        // Walk up like event bubbling, so nested elements can each have an action.
        while (el) {
            if (el.hasAttribute('data-prevent-default')) event.preventDefault();
            if (el.dataset.clickTarget) {
                const target = document.querySelector(el.dataset.clickTarget);
                if (target) target.click();
            }
            if (el.dataset.removeClosest) {
                const container = el.closest(el.dataset.removeClosest);
                if (container) container.remove();
            }
            if (el.dataset.action) callAction(el, el.dataset.action, event);
            if (el.hasAttribute('data-stop-propagation')) break;
            el = el.parentElement ? el.parentElement.closest(CLICK_SELECTOR) : null;
        }
    });

    document.addEventListener('change', function (event) {
        const el = event.target;
        if (!(el instanceof Element)) return;
        if (el.hasAttribute('data-navigate-on-change') && el.value) window.location.href = el.value;
        if (el.hasAttribute('data-submit-on-change') && el.form) el.form.submit();
        if (el.dataset.checkAll) {
            document.querySelectorAll(el.dataset.checkAll).forEach(checkbox => {
                checkbox.checked = el.checked;
            });
        }
        if (el.dataset.actionChange) callAction(el, el.dataset.actionChange, event);
    });

    document.addEventListener('input', function (event) {
        const el = event.target;
        if (el instanceof Element && el.dataset.actionInput) callAction(el, el.dataset.actionInput, event);
    });

    function handleImageError(img) {
        if (img.dataset.fallbackSrc && !img.dataset.fallbackApplied) {
            img.dataset.fallbackApplied = '1';
            img.src = img.dataset.fallbackSrc;
        }
        if (img.hasAttribute('data-hide-on-error')) img.classList.add('d-none');
    }

    // error does not bubble: listen in the capture phase.
    document.addEventListener('error', function (event) {
        if (event.target instanceof HTMLImageElement) handleImageError(event.target);
    }, true);

    // Images that failed before this listener existed.
    document.addEventListener('DOMContentLoaded', function () {
        document.querySelectorAll('img[data-fallback-src], img[data-hide-on-error]').forEach(img => {
            if (img.complete && img.naturalWidth === 0 && img.getAttribute('src')) handleImageError(img);
        });
    });
})();
