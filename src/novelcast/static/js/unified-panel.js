// novelcast/static/js/unified-panel.js
// Handles: add_story, metadata, author panels with config-driven behavior

const UnifiedPanel = (() => {
    'use strict';

    let panelStates = {}; // Track state per panel ID
    let handlers = {}; // Panel-type-specific handlers

    const $ = (id) => document.getElementById(id);
    const log = (type, ...args) => console.log(`[Panel:${type}]`, ...args);
    const err = (type, ...args) => console.error(`[Panel:${type}]`, ...args);

    // ─────────────────────────────────────────────────────────────────
    // PANEL STATE MANAGEMENT
    // ─────────────────────────────────────────────────────────────────

    function getState(panelId) {
        if (!panelStates[panelId]) {
            panelStates[panelId] = { isLoading: false, panelType: null };
        }
        return panelStates[panelId];
    }

    function setState(panelId, updates) {
        Object.assign(getState(panelId), updates);
    }

    // ─────────────────────────────────────────────────────────────────
    // CORE PANEL OPERATIONS
    // ─────────────────────────────────────────────────────────────────

    function setOpen(panelId, open) {
        const panel = $(`${panelId}`);
        const backdrop = $(`${panelId}-backdrop`);

        if (!panel || !backdrop) {
            console.warn(`Panel or backdrop not found for ${panelId}`);
            return;
        }

        panel.classList.toggle('open', open);
        backdrop.classList.toggle('open', open);
        panel.setAttribute('aria-hidden', open ? 'false' : 'true');
        document.body.style.overflow = open ? 'hidden' : '';
    }

    // ─────────────────────────────────────────────────────────────────
    // TAB SWITCHING
    // ─────────────────────────────────────────────────────────────────

    function switchTab(panelId, tabId, tabButton) {
        const panel = $(panelId);
        if (!panel) return;

        // Deactivate all tabs and hide all content
        panel.querySelectorAll('.unified-panel-tab').forEach((t) => {
            t.classList.remove('active');
        });
        panel.querySelectorAll('.unified-panel-content').forEach((c) => {
            c.style.display = 'none';
        });

        // Activate clicked tab and show content
        if (tabButton) tabButton.classList.add('active');
        const contentEl = $(`${tabId}-${panelId}`);
        if (contentEl) contentEl.style.display = '';
    }

    // ─────────────────────────────────────────────────────────────────
    // CONTEXT-AWARE ACTION BUTTON
    // ─────────────────────────────────────────────────────────────────

    function getActiveTabIndex(panelId) {
        const panel = $(panelId);
        if (!panel) return 0;

        const contents = panel.querySelectorAll('.unified-panel-content');
        for (let i = 0; i < contents.length; i++) {
            if (contents[i].style.display !== 'none') {
                return i;
            }
        }
        return 0;
    }

    function updateActionButton(panelId) {
        const state = getState(panelId);
        const btn = $(`addStoryActionBtn-${panelId}`);
        if (!btn || state.panelType !== 'add_story') return;

        btn.style.display = '';

        const tabIndex = getActiveTabIndex(panelId);

        switch (tabIndex) {
            case 0: // URL tab
                btn.innerHTML = '<i class="fa-solid fa-download"></i> Preview';
                btn.disabled = false;
                btn.onclick = () => handlers.add_story.previewMetadata(panelId);
                break;
            case 1: // Metadata tab
                btn.innerHTML = '<i class="fa-solid fa-arrow-right"></i> Select Chapters';
                btn.disabled = false;
                btn.onclick = () => handlers.add_story.switchTabByIndex(panelId, 2);
                break;
            case 2: // Chapters tab
                btn.innerHTML = '<i class="fa-solid fa-download"></i> Download';
                btn.disabled = false;
                btn.onclick = () => handlers.add_story.confirm(panelId);
                break;
            case 3: // Download tab
                btn.style.display = 'none';
                break;
        }
    }

    // ─────────────────────────────────────────────────────────────────
    // TAG HELPERS
    // ─────────────────────────────────────────────────────────────────

    function getTagValues(containerId, panelId) {
        const wrap = $(`${containerId}-${panelId}`);
        if (!wrap) return [];

        return Array.from(wrap.querySelectorAll('.tag'))
            .map((el) => el.dataset.value || el.textContent.split('\n')[0].trim())
            .filter(Boolean);
    }

    function parseCommaList(raw) {
        if (!raw) return [];
        return String(raw)
            .split(/,|;/)
            .map((item) => item.trim())
            .filter(Boolean);
    }

    function renderTagList(containerId, panelId, values) {
        const container = $(`${containerId}-${panelId}`);
        if (!container) return;

        // Remove existing tags
        container.querySelectorAll('.tag').forEach((el) => el.remove());

        const addBtn = container.querySelector('.tag-add');
        const list = Array.isArray(values) ? values : [];

        list.forEach((value) => {
            const tag = document.createElement('span');
            tag.className = 'tag';
            tag.dataset.value = value;
            tag.innerHTML =
                value +
                ' <button type="button" class="tag-remove" aria-label="Remove"><i class="fa-solid fa-xmark"></i></button>';

            tag.querySelector('.tag-remove').onclick = () => tag.remove();

            if (addBtn) container.insertBefore(tag, addBtn);
            else container.appendChild(tag);
        });
    }

    function collectTagList(containerId, panelId) {
        const container = $(`${containerId}-${panelId}`);
        if (!container) return [];

        const values = new Set();
        container.querySelectorAll('.tag').forEach((tag) => {
            const value = (tag.dataset.value || '').trim();
            if (value) values.add(value);
        });

        // Also collect from input
        const input = container.querySelector('.tag-entry');
        if (input) {
            parseCommaList(input.value).forEach((value) => values.add(value));
        }

        return Array.from(values);
    }

    // ─────────────────────────────────────────────────────────────────
    // AUTHOR LINK ROW HELPERS
    // (built via DOM APIs, not innerHTML-with-escaped-quotes, since HTML
    // attributes don't support backslash escaping the way JS strings do)
    // ─────────────────────────────────────────────────────────────────

    function createAuthorLinkRow(label, url) {
        const row = document.createElement('div');
        row.className = 'author-link-row';

        const labelInput = document.createElement('input');
        labelInput.type = 'text';
        labelInput.className = 'author-link-label';
        labelInput.placeholder = 'Label';
        labelInput.value = label || '';

        const urlInput = document.createElement('input');
        urlInput.type = 'text';
        urlInput.className = 'author-link-url';
        urlInput.placeholder = 'https://example.com';
        urlInput.value = url || '';

        const removeBtn = document.createElement('button');
        removeBtn.type = 'button';
        removeBtn.className = 'author-link-remove';
        removeBtn.innerHTML = '<i class="fa-solid fa-xmark"></i>';
        removeBtn.addEventListener('click', () => row.remove());

        row.append(labelInput, urlInput, removeBtn);
        return row;
    }

    function addAuthorLinkRow(panelId) {
        const wrap = $(`authorLinksWrap-${panelId}`);
        if (!wrap) return;

        const empty = wrap.querySelector('.author-links-empty');
        if (empty) empty.remove();

        wrap.appendChild(createAuthorLinkRow('', ''));
    }

    // ─────────────────────────────────────────────────────────────────
    // FORM HELPERS
    // ─────────────────────────────────────────────────────────────────

    function getVal(fieldId, panelId) {
        const node = $(`${fieldId}-${panelId}`);
        return node ? node.value.trim() : '';
    }

    function setVal(fieldId, panelId, value) {
        const node = $(`${fieldId}-${panelId}`);
        if (node) node.value = value || '';
    }

    function setStatus(panelId, msg, cls) {
        const statusEl = $(`status-${panelId}`);
        if (!statusEl) return;
        statusEl.textContent = msg;
        statusEl.className = 'unified-panel-status' + (cls ? ' ' + cls : '');
    }

    // ─────────────────────────────────────────────────────────────────
    // SAFE JSON FETCH
    // ─────────────────────────────────────────────────────────────────

    async function fetchJSON(url, options = {}) {
        const res = await fetch(url, options);
        const text = await res.text();

        if (!text) {
            throw new Error('Empty response from server');
        }

        try {
            return { ok: res.ok, data: JSON.parse(text), status: res.status };
        } catch (e) {
            console.error('Non-JSON response:', text);
            throw new Error('Server did not return valid JSON');
        }
    }

    function getApiError(result) {
        return result?.data?.detail ?? result?.data?.error?.message;
    }

    function getApiErrorMessage(result, fallback) {
        const detail = getApiError(result);
        return typeof detail === 'string' ? detail : detail?.message || fallback;
    }

    // ─────────────────────────────────────────────────────────────────
    // PANEL TYPE: ADD_STORY
    // ─────────────────────────────────────────────────────────────────

    handlers.add_story = {
        name: 'add_story',

        open(panelId) {
            setState(panelId, { panelType: 'add_story', selectedChapters: [] });
            setStatus(panelId, '', '');

            setVal('addStoryChapterRegex', panelId, '');

            // Reset all fields
            setVal('addStoryUrl', panelId, '');
            setVal('addStoryTitle', panelId, '');
            setVal('addStoryAuthor', panelId, '');
            setVal('addStorySubtitle', panelId, '');
            setVal('addStoryDescription', panelId, '');
            setVal('addStoryPublishYear', panelId, '');
            setVal('addStoryLanguage', panelId, '');
            setVal('addStoryFilenamePattern', panelId, '');
            const contentSourceEl = $(`addStoryContentSource-${panelId}`);
            if (contentSourceEl) contentSourceEl.value = 'file';
            renderTagList('addStoryGenresWrap', panelId, []);
            renderTagList('addStoryTagsWrap', panelId, []);
            renderTagList('addStorySeriesWrap', panelId, []);

            const chaptersList = $(`chaptersList-${panelId}`);
            if (chaptersList) chaptersList.innerHTML = '';

            const countEl = $(`chapterCountValue-${panelId}`);
            if (countEl) countEl.textContent = '—';

            this.switchTabByIndex(panelId, 0);
            setOpen(panelId, true);
        },

        close(panelId) {
            setOpen(panelId, false);
            setState(panelId, { selectedChapters: [] });
        },

        async previewMetadata(panelId) {
            const state = getState(panelId);
            if (state.isLoading) return;

            const url = getVal('addStoryUrl', panelId);
            if (!url) {
                setStatus(panelId, 'URL is required', 'error');
                return;
            }

            const chapterRegex = getVal('addStoryChapterRegex', panelId) || null;
            const filenamePattern = getVal('addStoryFilenamePattern', panelId) || null;

            setState(panelId, { isLoading: true });
            setStatus(panelId, 'Previewing…', '');

            try {
                const result = await fetchJSON('/api/stories/preview', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ url, chapter_regex: chapterRegex }),
                    filename_pattern: filenamePattern,
                });

                if (!result.ok) {
                    throw new Error(result.data.detail || 'Preview failed');
                }

                const data = result.data;

                // Populate fields
                setVal('addStoryTitle', panelId, data.title || '');
                setVal('addStoryAuthor', panelId, data.author || '');
                setVal('addStorySubtitle', panelId, data.subtitle || '');
                setVal('addStoryDescription', panelId, data.description || '');
                setVal('addStoryPublishYear', panelId, data.publish_year || '');
                setVal('addStoryLanguage', panelId, data.language || '');

                renderTagList('addStoryGenresWrap', panelId, data.genres || []);
                renderTagList('addStoryTagsWrap', panelId, data.tags || []);
                renderTagList('addStorySeriesWrap', panelId, data.series || []);

                setState(panelId, {
                    isLoading: false,
                    storySiteId: data.story_site_id || null,
                });
                // Update chapter count
                const countEl = $(`chapterCountValue-${panelId}`);
                if (countEl) countEl.textContent = data.chapter_count ?? '—';

                // Display chapters
                if (data.chapters && data.chapters.length > 0) {
                    this.displayChapters(panelId, data.chapters);
                }

                // Switch to metadata tab
                this.switchTabByIndex(panelId, 1);

                setStatus(panelId, '', '');
            } catch (e) {
                err('add_story', e);
                setStatus(panelId, e.message, 'error');
            } finally {
                setState(panelId, { isLoading: false });
            }
        },

        handleCoverFileSelect(panelId, inputEl) {
            handlers.metadata?.handleCoverFileSelect(panelId, inputEl);
        },
        toggleCoverUrlInput(panelId) {
            handlers.metadata?.toggleCoverUrlInput(panelId);
        },
        fetchCoverFromUrl(panelId) {
            handlers.metadata?.fetchCoverFromUrl(panelId);
        },
        removeCover(panelId) {
            handlers.metadata?.removeCover(panelId);
        },

        displayChapters(panelId, chapters) {
            const list = $(`chaptersList-${panelId}`);
            if (!list) return;

            list.innerHTML = chapters
                .map(
                    (ch, idx) => `
                <div class="chapter-item${ch.locked ? ' chapter-locked' : ''}">
                    <input 
                        type="checkbox" 
                        id="ch-${idx}-${panelId}"
                        data-chapter-number="${ch.number}"
                        ${ch.locked ? 'disabled' : 'checked'}
                        onchange="UnifiedPanel.updateChapterSelection('${panelId}')"
                    />
                    <label for="ch-${idx}-${panelId}">
                        <span class="chapter-number">Chapter ${ch.number}</span>
                        <span class="chapter-title">${ch.title || '(no title)'}</span>
                        ${ch.locked ? '<i class="fa-solid fa-lock chapter-lock-icon" title="Requires Patreon access"></i>' : ''}
                    </label>
                </div>
            `
                )
                .join('');

            const countEl = $(`chapterTotalCount-${panelId}`);
            if (countEl) countEl.textContent = chapters.length;

            this.updateChapterSelection(panelId);
        },

        updateChapterSelection(panelId) {
            const list = $(`chaptersList-${panelId}`);
            if (!list) return;

            const checkboxes = list.querySelectorAll('input[type="checkbox"]');
            const selected = Array.from(checkboxes)
                .filter((cb) => cb.checked)
                .map((cb) => parseInt(cb.dataset.chapterNumber));

            setState(panelId, { selectedChapters: selected });

            const countEl = $(`chapterSelectCount-${panelId}`);
            if (countEl) countEl.textContent = selected.length;
        },

        selectAllChapters(panelId) {
            const list = $(`chaptersList-${panelId}`);
            if (!list) return;
            list.querySelectorAll('input[type="checkbox"]:not(:disabled)').forEach((cb) => {
                cb.checked = true;
            });
            this.updateChapterSelection(panelId);
        },

        deselectAllChapters(panelId) {
            const list = $(`chaptersList-${panelId}`);
            if (!list) return;
            list.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
                cb.checked = false;
            });
            this.updateChapterSelection(panelId);
        },

        switchTabByIndex(panelId, index) {
            const panel = $(panelId);
            const tabs = panel.querySelectorAll('.unified-panel-tab');
            const contents = panel.querySelectorAll('.unified-panel-content');

            tabs.forEach((t) => t.classList.remove('active'));
            contents.forEach((c) => (c.style.display = 'none'));

            if (tabs[index]) tabs[index].classList.add('active');
            if (contents[index]) contents[index].style.display = '';

            updateActionButton(panelId);
        },

        async confirm(panelId) {
            const state = getState(panelId);
            if (state.isLoading) return;

            setState(panelId, { isLoading: true });

            // Switch to download tab briefly so user sees it triggered,
            // then close the panel — download continues in background
            this.switchTabByIndex(panelId, 3);

            setTimeout(() => this.close(panelId), 400); // brief flash then close

            try {
                const payload = {
                    url: getVal('addStoryUrl', panelId) || '',
                    title: getVal('addStoryTitle', panelId) || '',
                    author: getVal('addStoryAuthor', panelId) || '',
                    subtitle: getVal('addStorySubtitle', panelId) || '',
                    description: getVal('addStoryDescription', panelId) || '',
                    publish_year: getVal('addStoryPublishYear', panelId)
                        ? Number(getVal('addStoryPublishYear', panelId))
                        : null,
                    language: getVal('addStoryLanguage', panelId) || '',
                    series: collectTagList('addStorySeriesWrap', panelId),
                    genres: collectTagList('addStoryGenresWrap', panelId),
                    tags: collectTagList('addStoryTagsWrap', panelId),
                    chapter_regex: getVal('addStoryChapterRegex', panelId) || null,
                    content_source: $(`addStoryContentSource-${panelId}`)?.value || null,
                    filename_pattern: getVal('addStoryFilenamePattern', panelId) || null,
                    auto_update: $(`addStoryAutoUpdate-${panelId}`)?.checked || false,
                    hide__author_notes: $('metaHideAuthorNotes-')?.checked || true,
                    selected_chapters: state.selectedChapters.length > 0 ? state.selectedChapters : null,
                };

                log('add_story', 'Payload:', payload);

                const result = await fetchJSON('/api/stories/add', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                });

                if (!result.ok) {
                    throw new Error(result.data.detail || 'Failed to add story');
                }

                // Done — panel is already closed, nothing more to do here.
                // The backend will emit a WebSocket event when download completes.
            } catch (e) {
                err('add_story', e);
                // Panel is closed so we can't show status inside it.
                // Emit to whatever global notification system you have,
                // or reopen the panel with an error.
                console.error('[add_story] Download failed:', e.message);
            } finally {
                setState(panelId, { isLoading: false });
            }
        },
    };

    // ─────────────────────────────────────────────────────────────────
    // PANEL TYPE: METADATA
    // ─────────────────────────────────────────────────────────────────

    handlers.metadata = {
        name: 'metadata',
        storyId: null,
        authorId: null,
        originalAuthorName: '',

        open(panelId, storyId) {
            this.storyId = storyId;
            this.authorId = null;
            this.originalAuthorName = '';
            setVal('metaAuthorName', panelId, '');
            setState(panelId, { panelType: 'metadata' });
            setStatus(panelId, '', '');
            setOpen(panelId, true);
            this.loadData(panelId);
        },

        close(panelId) {
            setOpen(panelId, false);
        },

        async loadData(panelId) {
            if (!this.storyId) return;

            try {
                const result = await fetchJSON(`/api/stories/${this.storyId}`);
                if (result.ok) {
                    const st = result.data.story || {};
                    setVal('metaTitle', panelId, st.title || '');
                    setVal('metaSubtitle', panelId, st.subtitle || '');
                    setVal('metaDescription', panelId, st.description || '');
                    setVal('metaPublishYear', panelId, st.publish_year || '');
                    setVal('metaLanguage', panelId, st.language || '');
                    setVal('metaSourceUrl', panelId, st.source_url || '');

                    const chapterRegexGroup = $(`metaChapterRegexGroup-${panelId}`);
                    if (chapterRegexGroup) chapterRegexGroup.hidden = !st.is_patreon;
                    setVal('metaChapterRegex', panelId, st.chapter_regex || '');

                    const hideAuthorNotesEl = $(`metaHideAuthorNotes-${panelId}`);
                    if (hideAuthorNotesEl) hideAuthorNotesEl.checked = Boolean(st.hide_author_notes);

                    const autoUpdateEl = $(`metaAutoUpdate-${panelId}`);
                    if (autoUpdateEl) autoUpdateEl.checked = Boolean(st.auto_update);

                    const telegramNotificationsEl = $(`metaTelegramNotifications-${panelId}`);
                    if (telegramNotificationsEl) {
                        telegramNotificationsEl.checked = st.telegram_notifications !== false;
                    }

                    this.renderCoverPreview(panelId, st.cover_path);

                    renderTagList('metaSeriesWrap', panelId, st.series_list || parseCommaList(st.series));
                    renderTagList('metaGenresWrap', panelId, st.genres_list || parseCommaList(st.genres));
                    renderTagList('metaTagsWrap', panelId, st.tags_list || parseCommaList(st.tags));
                }
            } catch (_) {}

            // Load author
            try {
                const result = await fetchJSON(`/api/stories/${this.storyId}/authors`);
                if (result.ok) {
                    const authors = result.data.authors || [];
                    if (authors.length > 0) {
                        const a = authors[0];
                        this.authorId = a.id;
                        this.originalAuthorName = a.name || '';
                        setVal('metaAuthorName', panelId, a.name || '');
                    }
                }
            } catch (_) {}
        },

        async save(panelId) {
            const saveBtn = $(`metaSaveBtn-${panelId}`);
            if (saveBtn) saveBtn.disabled = true;
            setStatus(panelId, 'Saving…', '');

            try {
                const title = getVal('metaTitle', panelId);
                const authorName = getVal('metaAuthorName', panelId);
                const sourceUrl = getVal('metaSourceUrl', panelId) || null;

                if (!title) {
                    throw new Error('Title is required');
                }

                const payload = {
                    title,
                    author: authorName || null,
                    author_id: this.authorId,
                    subtitle: getVal('metaSubtitle', panelId) || null,
                    description: getVal('metaDescription', panelId) || null,
                    publish_year: getVal('metaPublishYear', panelId)
                        ? parseInt(getVal('metaPublishYear', panelId), 10)
                        : null,
                    language: getVal('metaLanguage', panelId) || null,
                    series: collectTagList('metaSeriesWrap', panelId),
                    genres: collectTagList('metaGenresWrap', panelId),
                    tags: collectTagList('metaTagsWrap', panelId),
                    source_url: sourceUrl,
                    auto_update: $(`metaAutoUpdate-${panelId}`)?.checked || false,
                    telegram_notifications: $(`metaTelegramNotifications-${panelId}`)?.checked || false,
                    hide_author_notes: $(`metaHideAuthorNotes-${panelId}`)?.checked || false,
                };

                // Only sent for Patreon stories; an empty value clears the filter.
                const chapterRegexGroup = $(`metaChapterRegexGroup-${panelId}`);
                if (chapterRegexGroup && !chapterRegexGroup.hidden) {
                    payload.chapter_regex = getVal('metaChapterRegex', panelId);
                }

                const result = await fetchJSON(`/api/stories/${this.storyId}/metadata`, {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                });

                if (!result.ok) {
                    const conflict = getApiError(result)?.conflict;
                    if (result.status === 409 && conflict) {
                        this._pendingPayload = payload;
                        setStatus(panelId, '', '');
                        this.showAuthorMergePrompt(panelId, conflict);
                        return;
                    }
                    console.log(result);
                    throw new Error(getApiErrorMessage(result, 'Failed to save'));
                }

                const normalizeName = (name) => name.trim().replace(/[_\s]+/g, ' ').toLowerCase();
                const isNewAuthor =
                    !this.authorId || normalizeName(authorName) !== normalizeName(this.originalAuthorName);
                if (isNewAuthor && authorName && sourceUrl && !/[;,]/.test(authorName)) {
                    await this.fetchNewAuthorProfile(panelId, authorName, sourceUrl);
                    return;
                }

                setStatus(panelId, 'Saved!', 'success');
                // Reload so server-rendered fields (title, description, meta
                // grid, etc.) reflect what was just saved.
                setTimeout(() => {
                    this.close(panelId);
                    window.location.reload();
                }, 800);
            } catch (e) {
                err('metadata', e);
                setStatus(panelId, e.message, 'error');
            } finally {
                if (saveBtn) saveBtn.disabled = false;
            }
        },

        async fetchNewAuthorProfile(panelId, authorName, sourceUrl) {
            const startedAt = Date.now();
            setStatus(panelId, 'Story saved. Fetching the new author profile…', '');
            const progressTimer = window.setInterval(() => {
                const seconds = Math.floor((Date.now() - startedAt) / 1000);
                setStatus(
                    panelId,
                    `Story saved. Still fetching the author profile… ${seconds}s elapsed.`,
                    '',
                );
            }, 5000);

            try {
                const authorsResult = await fetchJSON(`/api/stories/${this.storyId}/authors`);
                if (!authorsResult.ok) {
                    throw new Error(getApiErrorMessage(authorsResult, 'Could not load the new author'));
                }

                const normalizeName = (name) => name.trim().replace(/[_\s]+/g, ' ').toLowerCase();
                const author = (authorsResult.data.authors || []).find(
                    (item) => normalizeName(item.name || '') === normalizeName(authorName),
                );
                if (!author) {
                    throw new Error('Could not find the new author after saving the story');
                }

                const importResult = await fetchJSON(`/api/stories/authors/${author.id}/profile/import`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ source_url: sourceUrl }),
                });
                if (!importResult.ok) {
                    throw new Error(getApiErrorMessage(importResult, 'Could not fetch the author profile'));
                }

                setStatus(panelId, `Story saved and profile info imported for ${author.name}.`, 'success');
            } catch (error) {
                setStatus(
                    panelId,
                    `Story saved, but automatic profile fetch failed: ${error.message}`,
                    'error',
                );
            } finally {
                window.clearInterval(progressTimer);
                window.setTimeout(() => {
                    this.close(panelId);
                    window.location.reload();
                }, 1800);
            }
        },

        async updateNow(panelId) {
            await this.startToolJob(panelId, `/api/sync/update/story/${this.storyId}`, 'Story update started');
        },

        async refreshMetadata(panelId) {
            await this.startToolJob(panelId, `/api/sync/metadata/story/${this.storyId}`, 'Metadata refresh started');
        },

        async startToolJob(panelId, url, successMessage) {
            if (!this.storyId) return;
            setStatus(panelId, 'Starting…', '');

            try {
                const result = await fetchJSON(url, { method: 'POST' });
                if (!result.ok) throw new Error(getApiErrorMessage(result, 'Action failed'));
                setStatus(panelId, successMessage, 'success');
                setTimeout(() => this.close(panelId), 700);
            } catch (e) {
                setStatus(panelId, e.message, 'error');
            }
        },

        async resetProgress(panelId) {
            if (!this.storyId || !confirm('Reset reading progress for this story?')) return;
            setStatus(panelId, 'Resetting progress…', '');

            try {
                const result = await fetchJSON(`/api/story-progress/${this.storyId}`, { method: 'DELETE' });
                if (!result.ok) throw new Error(getApiErrorMessage(result, 'Failed to reset progress'));
                setStatus(panelId, 'Reading progress reset', 'success');
                setTimeout(() => window.location.reload(), 700);
            } catch (e) {
                setStatus(panelId, e.message, 'error');
            }
        },

        showAuthorMergePrompt(panelId, conflict) {
            const statusEl = $(`status-${panelId}`);
            if (!statusEl) return;

            this.clearAuthorMergePrompt(panelId);

            const box = document.createElement('div');
            box.id = `authorMergePrompt-${panelId}`;
            box.className = 'unified-panel-conflict';

            const msg = document.createElement('p');
            msg.textContent = `An author named "${conflict.name}" already exists. Merge this story's author into them?`;
            box.appendChild(msg);

            const btnRow = document.createElement('div');
            btnRow.className = 'unified-panel-conflict-actions';

            const mergeBtn = document.createElement('button');
            mergeBtn.type = 'button';
            mergeBtn.className = 'btn btn-primary';
            mergeBtn.textContent = `Merge into "${conflict.name}"`;
            mergeBtn.onclick = () => this.confirmAuthorMerge(panelId, conflict.id);

            const cancelBtn = document.createElement('button');
            cancelBtn.type = 'button';
            cancelBtn.className = 'btn btn-link';
            cancelBtn.textContent = 'Cancel';
            cancelBtn.onclick = () => this.clearAuthorMergePrompt(panelId);

            btnRow.append(mergeBtn, cancelBtn);
            box.appendChild(btnRow);
            statusEl.insertAdjacentElement('afterend', box);
        },

        clearAuthorMergePrompt(panelId) {
            const existing = $(`authorMergePrompt-${panelId}`);
            if (existing) existing.remove();
        },

        async confirmAuthorMerge(panelId, primaryAuthorId) {
            const saveBtn = $(`metaSaveBtn-${panelId}`);
            if (saveBtn) saveBtn.disabled = true;
            this.clearAuthorMergePrompt(panelId);
            setStatus(panelId, 'Merging author…', '');

            try {
                const result = await fetchJSON(`/api/stories/authors/${primaryAuthorId}/merge`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ duplicate_ids: [this.authorId] }),
                });
                if (!result.ok) throw new Error(result.data.detail || 'Failed to merge author');

                this.authorId = primaryAuthorId;
                setVal('metaAuthorName', panelId, result.data.author?.name || '');
                await this.save(panelId);
            } catch (e) {
                err('metadata', e);
            } finally {
                if (saveBtn) saveBtn.disabled = false;
                this._pendingPayload = null;
            }
        },

        renderCoverPreview(panelId, coverPath) {
            const preview = $(`coverPreview-${panelId}`);
            const removeBtn = $(`coverRemoveBtn-${panelId}`);
            if (!preview) return;

            if (coverPath) {
                preview.innerHTML = `<img src="/covers?path=${encodeURIComponent(coverPath)}" alt="Cover" />`;
                if (removeBtn) removeBtn.style.display = '';
            } else {
                preview.innerHTML = `<i class="fa-solid fa-image"></i><p>No cover image</p>`;
                if (removeBtn) removeBtn.style.display = 'none';
            }
        },

        async handleCoverFileSelect(panelId, inputEl) {
            const file = inputEl.files?.[0];
            if (!file || !this.storyId) return;

            // instant local preview while the upload is in flight
            const preview = $(`coverPreview-${panelId}`);
            const localUrl = URL.createObjectURL(file);
            if (preview) preview.innerHTML = `<img src="${localUrl}" alt="Cover" />`;

            const statusEl = $(`coverStatus-${panelId}`);
            if (statusEl) {
                statusEl.textContent = 'Uploading…';
                statusEl.className = 'unified-panel-status';
            }

            try {
                const formData = new FormData();
                formData.append('file', file);

                const res = await fetch(`/api/stories/${this.storyId}/cover`, { method: 'POST', body: formData });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Upload failed');

                if (preview) preview.innerHTML = `<img src="${data.cover_url}" alt="Cover" />`;
                const removeBtn = $(`coverRemoveBtn-${panelId}`);
                if (removeBtn) removeBtn.style.display = '';
                if (statusEl) {
                    statusEl.textContent = result.data.status === 'linked' ? 'Cover linked' : 'Cover updated';
                    statusEl.className = 'unified-panel-status success';
                }
            } catch (e) {
                if (statusEl) {
                    statusEl.textContent = e.message;
                    statusEl.className = 'unified-panel-status error';
                }
            } finally {
                inputEl.value = '';
            }
        },

        toggleCoverUrlInput(panelId) {
            const row = $(`coverUrlRow-${panelId}`);
            if (row) row.style.display = row.style.display === 'none' ? '' : 'none';
        },

        async fetchCoverFromUrl(panelId) {
            const url = getVal('coverUrlInput', panelId);
            if (!url || !this.storyId) return;

            const statusEl = $(`coverStatus-${panelId}`);
            if (statusEl) {
                statusEl.textContent = 'Fetching…';
                statusEl.className = 'unified-panel-status';
            }

            try {
                const result = await fetchJSON(`/api/stories/${this.storyId}/cover/from-url`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ url }),
                });
                if (!result.ok) throw new Error(result.data.detail || 'Fetch failed');

                const preview = $(`coverPreview-${panelId}`);
                if (preview) preview.innerHTML = `<img src="${result.data.cover_url}" alt="Cover" />`;
                const removeBtn = $(`coverRemoveBtn-${panelId}`);
                if (removeBtn) removeBtn.style.display = '';
                setVal('coverUrlInput', panelId, '');
                $(`coverUrlRow-${panelId}`).style.display = 'none';

                if (statusEl) {
                    statusEl.textContent = 'Cover updated';
                    statusEl.className = 'unified-panel-status success';
                }
            } catch (e) {
                if (statusEl) {
                    statusEl.textContent = e.message;
                    statusEl.className = 'unified-panel-status error';
                }
            }
        },

        async removeCover(panelId) {
            if (!this.storyId) return;
            try {
                const result = await fetchJSON(`/api/stories/${this.storyId}/cover`, { method: 'DELETE' });
                if (!result.ok) throw new Error(result.data.detail || 'Failed to remove cover');
                this.renderCoverPreview(panelId, null);
            } catch (e) {
                err('metadata', e);
            }
        },
    };

    // ─────────────────────────────────────────────────────────────────
    // PANEL TYPE: AUTHOR
    // ─────────────────────────────────────────────────────────────────

    handlers.author = {
        name: 'author',
        storyId: null,
        authorId: null,
        _pendingPayload: null, // payload from the save attempt that hit a 409

        open(panelId, storyId, authorId) {
            this.storyId = storyId || null;
            this.authorId = authorId || null;
            this._pendingPayload = null;
            const deleteBtn = $(`authorDeleteBtn-${panelId}`);
            if (deleteBtn) deleteBtn.style.display = this.authorId ? '' : 'none';
            setState(panelId, { panelType: 'author' });
            setStatus(panelId, '', '');
            this.clearConflictPrompt(panelId);
            setOpen(panelId, true);
            this.loadData(panelId);
        },

        close(panelId) {
            setOpen(panelId, false);
            this.clearConflictPrompt(panelId);
            this._pendingPayload = null;
        },

        async loadData(panelId) {
            if (!this.authorId) return;

            try {
                const result = this.storyId
                    ? await fetchJSON(`/api/stories/${this.storyId}/authors`)
                    : await fetchJSON(`/api/stories/authors/${this.authorId}`);

                if (result.ok) {
                    let author = null;
                    if (this.storyId) {
                        const authors = result.data.authors || [];
                        author = authors.find((a) => a.id === this.authorId);
                    } else {
                        author = result.data.author || null;
                    }

                    if (author) {
                        setVal('authorName', panelId, author.name || '');
                        setVal('authorBio', panelId, author.bio || '');
                        setVal('authorPicturePath', panelId, author.picture_path || '');

                        const linksWrap = $(`authorLinksWrap-${panelId}`);
                        if (linksWrap) {
                            linksWrap.innerHTML = '';
                            const links = Array.isArray(author.links) ? author.links : [];
                            if (links.length === 0) {
                                const empty = document.createElement('p');
                                empty.className = 'author-links-empty';
                                empty.textContent = 'No links yet.';
                                linksWrap.appendChild(empty);
                            } else {
                                links.forEach((link) => {
                                    linksWrap.appendChild(createAuthorLinkRow(link.label || '', link.url || ''));
                                });
                            }
                        }

                        const preview = $(`authorCoverPreview-${panelId}`);
                        if (preview) {
                            const picturePath = author.picture_path || '';
                            const pictureUrl = author.picture_url || (picturePath.startsWith('http') ? picturePath : picturePath ? `/covers?path=${encodeURIComponent(picturePath)}` : '');
                            if (pictureUrl) {
                                preview.innerHTML = `<img src="${pictureUrl}" alt="Author cover" />`;
                                preview.classList.add('has-image');
                            } else {
                                preview.innerHTML = '<div class="cover-placeholder"><i class="fa-solid fa-image"></i><p>No cover image</p></div>';
                                preview.classList.remove('has-image');
                            }
                        }
                    }
                }
            } catch (_) {}
        },

        async fetchProfile(panelId) {
            const authorId = this.authorId;
            if (!authorId) {
                setStatus(panelId, 'Save the author before fetching profile info.', 'error');
                return;
            }

            const fetchButton = $(`authorFetchProfileBtn-${panelId}`);
            if (fetchButton?.disabled) return;
            if (fetchButton) fetchButton.disabled = true;

            const sourceUrl = getVal('authorSourceUrl', panelId);
            const sourceName = sourceUrl.includes('royalroad.com') ? 'Royal Road' : 'source';
            const startedAt = Date.now();
            setStatus(panelId, `Contacting ${sourceName}…`, '');
            const progressTimer = window.setInterval(() => {
                const seconds = Math.floor((Date.now() - startedAt) / 1000);
                const hint =
                    seconds >= 15
                        ? " Royal Road's security check can take up to three minutes."
                        : '';
                setStatus(panelId, `Still waiting for ${sourceName}… ${seconds}s elapsed.${hint}`, '');
            }, 5000);

            try {
                const result = await fetchJSON(`/api/stories/authors/${authorId}/profile/fetch`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ source_url: sourceUrl || null }),
                });
                if (!result.ok) throw new Error(getApiErrorMessage(result, 'Could not fetch author profile'));

                const profile = result.data.profile || {};
                const found = [];
                let pictureStatus = '';
                if (profile.name && !getVal('authorName', panelId)) {
                    setVal('authorName', panelId, profile.name);
                    found.push('name');
                }
                if (profile.bio && !getVal('authorBio', panelId)) {
                    setVal('authorBio', panelId, profile.bio);
                    found.push('biography');
                }
                const currentPicture = getVal('authorPicturePath', panelId);
                if (!profile.picture_url) {
                    pictureStatus = 'No author picture was found on the profile.';
                } else if (currentPicture === profile.picture_url) {
                    pictureStatus = 'The profile picture is already set.';
                } else if (
                    !currentPicture ||
                    confirm('Replace the current author picture with the fetched profile picture?')
                ) {
                    setVal('authorPicturePath', panelId, profile.picture_url);
                    const preview = $(`authorCoverPreview-${panelId}`);
                    if (preview) {
                        const image = document.createElement('img');
                        image.src = profile.picture_url;
                        image.alt = 'Author picture';
                        preview.replaceChildren(image);
                        preview.classList.add('has-image');
                    }
                    found.push('picture');
                    pictureStatus = 'Review and Save to keep it.';
                } else {
                    pictureStatus = 'The existing picture was kept.';
                }

                const linksWrap = $(`authorLinksWrap-${panelId}`);
                if (linksWrap) {
                    const existingUrls = new Set(
                        [...linksWrap.querySelectorAll('.author-link-url')]
                            .map((input) => input.value.trim())
                            .filter(Boolean),
                    );
                    (profile.links || []).forEach((link) => {
                        if (!link.url || existingUrls.has(link.url)) return;
                        linksWrap.querySelector('.author-links-empty')?.remove();
                        linksWrap.appendChild(createAuthorLinkRow(link.label || '', link.url));
                        existingUrls.add(link.url);
                        found.push('link');
                    });
                }

                const linkCount = found.filter((item) => item === 'link').length;
                const summary = [
                    ...found.filter((item) => item !== 'link'),
                    ...(linkCount ? [`${linkCount} link${linkCount === 1 ? '' : 's'}`] : []),
                ];
                const message = summary.length
                    ? `Found profile info: ${summary.join(', ')}. ${pictureStatus}`
                    : `No new profile fields were added. ${pictureStatus}`;
                setStatus(panelId, message, profile.picture_url || summary.length ? 'success' : 'error');
            } catch (e) {
                setStatus(panelId, `Profile fetch failed: ${e.message}`, 'error');
            } finally {
                window.clearInterval(progressTimer);
                if (fetchButton) fetchButton.disabled = false;
            }
        },

        _buildPayload(panelId) {
            const name = getVal('authorName', panelId);
            if (!name) {
                throw new Error('Author name is required');
            }

            const linksWrap = $(`authorLinksWrap-${panelId}`);
            const links = [];
            if (linksWrap) {
                linksWrap.querySelectorAll('.author-link-row').forEach((row) => {
                    const label = row.querySelector('.author-link-label')?.value?.trim() || '';
                    const url = row.querySelector('.author-link-url')?.value?.trim() || '';
                    if (label && url) links.push({ label, url });
                });
            }

            return {
                name,
                bio: getVal('authorBio', panelId) || null,
                picture_path: getVal('authorPicturePath', panelId) || null,
                links,
            };
        },

        _saveUrl() {
            return this.storyId
                ? `/api/stories/${this.storyId}/authors/${this.authorId}`
                : `/api/stories/authors/${this.authorId}`;
        },

        async save(panelId) {
            const saveBtn = $(`authorSaveBtn-${panelId}`);
            if (saveBtn) saveBtn.disabled = true;
            this.clearConflictPrompt(panelId);
            setStatus(panelId, 'Saving…', '');

            try {
                const payload = this._buildPayload(panelId);

                const result = await fetchJSON(this._saveUrl(), {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                });

                if (!result.ok) {
                    if (result.status === 409) {
                        const conflict = getApiError(result)?.conflict;
                        if (conflict) {
                            this._pendingPayload = payload;
                            setStatus(panelId, '', '');
                            this.showConflictPrompt(panelId, conflict);
                            return;
                        }
                    }
                    console.log(result);
                    throw new Error(getApiErrorMessage(result, 'Failed to save'));
                }

                setStatus(panelId, 'Saved!', 'success');
                // Reload so server-rendered author info (name, bio, links)
                // reflects what was just saved.
                setTimeout(() => {
                    this.close(panelId);
                    window.location.reload();
                }, 800);
            } catch (e) {
                err('author', e);
                setStatus(panelId, e.message, 'error');
            } finally {
                if (saveBtn) saveBtn.disabled = false;
            }
        },

        async delete(panelId) {
            if (!this.authorId) return;
            const name = getVal('authorName', panelId) || 'this author';
            if (
                !confirm(
                    `Delete "${name}"? This removes the author and their profile links from NovelCast, but does not delete any stories.`,
                )
            ) {
                return;
            }

            const deleteBtn = $(`authorDeleteBtn-${panelId}`);
            if (deleteBtn) deleteBtn.disabled = true;
            setStatus(panelId, 'Deleting author…', '');
            try {
                const result = await fetchJSON(`/api/stories/authors/${this.authorId}`, {
                    method: 'DELETE',
                });
                if (!result.ok) {
                    throw new Error(getApiErrorMessage(result, 'Failed to delete author'));
                }

                setStatus(panelId, 'Author deleted.', 'success');
                window.setTimeout(() => {
                    this.close(panelId);
                    if (this.storyId) {
                        window.location.reload();
                    } else {
                        window.location.href = '/authors';
                    }
                }, 500);
            } catch (error) {
                setStatus(panelId, error.message, 'error');
                if (deleteBtn) deleteBtn.disabled = false;
            }
        },

        // ── merge conflict prompt ────────────────────────────────────────

        showConflictPrompt(panelId, conflict) {
            const statusEl = $(`status-${panelId}`);
            if (!statusEl) return;

            this.clearConflictPrompt(panelId);

            const box = document.createElement('div');
            box.id = `authorConflictPrompt-${panelId}`;
            box.className = 'unified-panel-conflict';

            const msg = document.createElement('p');
            msg.textContent = `An author named "${conflict.name}" already exists. Merge into them, or save this as a separate author anyway?`;
            box.appendChild(msg);

            const btnRow = document.createElement('div');
            btnRow.className = 'unified-panel-conflict-actions';

            const mergeBtn = document.createElement('button');
            mergeBtn.type = 'button';
            mergeBtn.className = 'btn btn-primary';
            mergeBtn.textContent = `Merge into "${conflict.name}"`;
            mergeBtn.onclick = () => this.confirmMerge(panelId, conflict.id);

            const forceBtn = document.createElement('button');
            forceBtn.type = 'button';
            forceBtn.className = 'btn btn-secondary';
            forceBtn.textContent = 'Save as separate author';
            forceBtn.onclick = () => this.forceSave(panelId);

            const cancelBtn = document.createElement('button');
            cancelBtn.type = 'button';
            cancelBtn.className = 'btn btn-link';
            cancelBtn.textContent = 'Cancel';
            cancelBtn.onclick = () => this.clearConflictPrompt(panelId);

            btnRow.append(mergeBtn, forceBtn, cancelBtn);
            box.appendChild(btnRow);

            statusEl.insertAdjacentElement('afterend', box);
        },

        clearConflictPrompt(panelId) {
            const existing = $(`authorConflictPrompt-${panelId}`);
            if (existing) existing.remove();
        },

        async confirmMerge(panelId, primaryAuthorId) {
            const saveBtn = $(`authorSaveBtn-${panelId}`);
            if (saveBtn) saveBtn.disabled = true;
            this.clearConflictPrompt(panelId);
            setStatus(panelId, 'Merging…', '');

            try {
                const result = await fetchJSON(`/api/stories/authors/${primaryAuthorId}/merge`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ duplicate_ids: [this.authorId] }),
                });

                if (!result.ok) {
                    throw new Error(result.data.detail || 'Failed to merge');
                }

                setStatus(panelId, 'Merged!', 'success');
                setTimeout(() => {
                    this.close(panelId);
                    if (this.storyId) {
                        window.location.reload();
                    } else {
                        window.location.href = `/authors/${primaryAuthorId}`;
                    }
                }, 800);
            } catch (e) {
                err('author', e);
                setStatus(panelId, e.message, 'error');
            } finally {
                if (saveBtn) saveBtn.disabled = false;
                this._pendingPayload = null;
            }
        },

        async forceSave(panelId) {
            const saveBtn = $(`authorSaveBtn-${panelId}`);
            if (saveBtn) saveBtn.disabled = true;
            this.clearConflictPrompt(panelId);
            setStatus(panelId, 'Saving…', '');

            try {
                const payload = this._pendingPayload || this._buildPayload(panelId);

                const result = await fetchJSON(this._saveUrl(), {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ ...payload, force: true }),
                });

                if (!result.ok) {
                    throw new Error(result.data.detail || 'Failed to save');
                }

                setStatus(panelId, 'Saved!', 'success');
                setTimeout(() => {
                    this.close(panelId);
                    window.location.reload();
                }, 800);
            } catch (e) {
                err('author', e);
                setStatus(panelId, e.message, 'error');
            } finally {
                if (saveBtn) saveBtn.disabled = false;
                this._pendingPayload = null;
            }
        },
    };

    // ─────────────────────────────────────────────────────────────────
    // PUBLIC API
    // ─────────────────────────────────────────────────────────────────

    return {
        // Open panel by type
        open(panelType, panelId, ...args) {
            const handler = handlers[panelType];
            if (!handler) {
                console.warn(`Unknown panel type: ${panelType}`);
                return;
            }
            handler.open(panelId, ...args);
        },

        // Close panel
        close(panelId) {
            const state = getState(panelId);
            const handler = handlers[state.panelType];
            if (handler) handler.close(panelId);
        },

        // Switch tab
        switchTab(panelId, tabId, btn) {
            switchTab(panelId, tabId, btn);
            updateActionButton(panelId);
        },

        // Handle action
        handleAction(panelId, actionId) {
            const state = getState(panelId);
            const handler = handlers[state.panelType];
            if (!handler) return;

            const action = handler[actionId];
            if (typeof action === 'function') {
                action.call(handler, panelId);
            }
        },

        // Add story specific
        updateChapterSelection(panelId) {
            handlers.add_story?.updateChapterSelection(panelId);
        },

        selectAllChapters(panelId) {
            handlers.add_story?.selectAllChapters(panelId);
        },

        deselectAllChapters(panelId) {
            handlers.add_story?.deselectAllChapters(panelId);
        },

        // Metadata specific
        // (methods called from template actions)
        previewMetadata(panelId) {
            handlers.add_story?.previewMetadata(panelId);
        },

        confirm(panelId) {
            handlers.add_story?.confirm(panelId);
        },

        handleCoverFileSelect(panelId, inputEl) {
            handlers.metadata?.handleCoverFileSelect(panelId, inputEl);
        },

        toggleCoverUrlInput(panelId) {
            handlers.metadata?.toggleCoverUrlInput(panelId);
        },

        fetchCoverFromUrl(panelId) {
            handlers.metadata?.fetchCoverFromUrl(panelId);
        },

        removeCover(panelId) {
            handlers.metadata?.removeCover(panelId);
        },

        // Update button text/action based on active tab
        updateActionButton(panelId) {
            updateActionButton(panelId);
        },

        // Author links
        addAuthorLinkRow(panelId) {
            addAuthorLinkRow(panelId);
        },

        fetchAuthorProfile(panelId) {
            handlers.author?.fetchProfile(panelId);
        },
    };
})();