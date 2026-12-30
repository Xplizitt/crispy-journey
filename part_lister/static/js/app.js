/*
 * Part Lister - Main JavaScript file for the primary user interface.
 *
 * Project Overview:
 * This application allows users to manage a database of parts and create pick lists.
 * This file contains the JavaScript for the main, modern interface, which uses Bootstrap 5.
 * It is NOT used by the simplified scanner interface.
 *
 * Core Technologies:
 * - Backend: Flask (Python)
 * - Database: SQLite
 * - Frontend (Main Interface): Bootstrap 5, Jinja2 templates
 *
 * Key Features Handled by this File:
 * - AJAX for adding parts and list items without a full page reload.
 * - Dynamic updates to the UI (e.g., toggling thumbnails with button state, theme switching).
 * - Handling for the image gallery modal on the Part View page.
 * - Automatic polling for list updates on the main list page (also updates item count badge).
 * - Bootstrap Toast notification after barcode add-to-list.
 * - Inline stock quantity editing in admin table (saves via fetch on change).
 * - Drag-and-drop upload zone on gallery page.
 *
 * Notes for Future Agents:
 * - Please update this header comment with any major changes or new requirements.
 * - This file is for the main interface only. Do not add code here that is intended for the scanner interface.
 * - The scanner interface (`scanner.html`) contains its own, simplified JavaScript.
 * - The code uses modern JavaScript features that are not compatible with old browsers like IE on Windows CE.
 */
(function() {
    var originalTitle = document.title;

    function onInputFocus(event) {
        var target = event.target || event.srcElement;
        var inputName = target.id || target.name;
        if (inputName) {
            var capitalizedInputName = inputName.charAt(0).toUpperCase() + inputName.slice(1);
            document.title = originalTitle + ' - ' + capitalizedInputName;
        }
    }

    function onInputBlur() {
        document.title = originalTitle;
    }

    window.setupTitleUpdates = function() {
        var inputs = document.getElementsByTagName('input');
        for (var i = 0; i < inputs.length; i++) {
            if (inputs[i].type !== 'submit' && inputs[i].type !== 'hidden') {
                if (inputs[i].addEventListener) {
                    inputs[i].addEventListener('focus', onInputFocus);
                    inputs[i].addEventListener('blur', onInputBlur);
                } else if (inputs[i].attachEvent) { // IE8 and below
                    inputs[i].attachEvent('onfocus', onInputFocus);
                    inputs[i].attachEvent('onblur', onInputBlur);
                }
            }
        }
    };

    window.setupEnterKeyRedirect = function(formId, fromId, toId) {
        var fromElement = document.getElementById(fromId);
        var toElement = document.getElementById(toId);
        var formElement = document.getElementById(formId);

        if (fromElement && toElement && formElement) {
            var onKeyDown = function(event) {
                if (event.keyCode === 13) {
                    var target = event.target || event.srcElement;
                    if (target.id === fromId) {
                        event.preventDefault ? event.preventDefault() : (event.returnValue = false);
                        toElement.focus();
                    }
                }
            };
            if (fromElement.addEventListener) {
                fromElement.addEventListener('keydown', onKeyDown);
            } else if (fromElement.attachEvent) {
                fromElement.attachEvent('onkeydown', onKeyDown);
            }
        }
    };

    let lastPolledPayload = null;

    function escapeHtml(str) {
        if (str === null || str === undefined) return '';
        return String(str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function applyCurrentThumbnailVisibility() {
        const showThumbnails = localStorage.getItem('showThumbnails') !== 'false';
        document.querySelectorAll('.thumbnail-col').forEach(col => {
            col.style.display = showThumbnails ? '' : 'none';
        });
    }

    function setupThumbnailToggle() {
        const toggleBtn = document.getElementById('toggle-thumbnails-btn');
        const printToggleBtn = document.getElementById('toggle-thumbnails-btn-print');
        let showThumbnails = localStorage.getItem('showThumbnails') !== 'false';

        function applyThumbnailVisibility() {
            document.querySelectorAll('.thumbnail-col').forEach(col => {
                col.style.display = showThumbnails ? '' : 'none';
            });
        }

        function updateToggleBtnState(btn) {
            if (!btn) return;
            if (showThumbnails) {
                btn.textContent = 'Hide Thumbnails';
                btn.classList.remove('btn-outline-secondary');
                btn.classList.add('btn-secondary');
            } else {
                btn.textContent = 'Show Thumbnails';
                btn.classList.remove('btn-secondary');
                btn.classList.add('btn-outline-secondary');
            }
        }

        applyThumbnailVisibility();
        updateToggleBtnState(toggleBtn);
        updateToggleBtnState(printToggleBtn);

        if (toggleBtn) {
            toggleBtn.addEventListener('click', () => {
                showThumbnails = !showThumbnails;
                localStorage.setItem('showThumbnails', showThumbnails);
                applyThumbnailVisibility();
                updateToggleBtnState(toggleBtn);
            });
        }

        if (printToggleBtn) {
            printToggleBtn.addEventListener('click', () => {
                showThumbnails = !showThumbnails;
                applyThumbnailVisibility();
                updateToggleBtnState(printToggleBtn);
            });
        }
    }

    function setupThemeSwitcher() {
        const dropdownItems = document.querySelectorAll('[data-theme]');
        const body = document.body;
        const icon = document.getElementById('theme-switcher-icon');

        const setTheme = (theme) => {
            const normalized = theme === 'dark' ? 'dark' : 'light';
            document.documentElement.setAttribute('data-bs-theme', normalized);
            body.classList.toggle('dark-theme', normalized === 'dark');
            if (icon) {
                icon.className = normalized === 'dark' ? 'bi bi-moon-stars-fill' : 'bi bi-sun-fill';
            }
            localStorage.setItem('theme', normalized);
        };

        dropdownItems.forEach(item => {
            item.addEventListener('click', (e) => {
                e.preventDefault();
                const theme = item.getAttribute('data-theme');
                setTheme(theme);
            });
        });

        // Apply saved theme on page load
        const savedTheme = localStorage.getItem('theme') || 'light';
        setTheme(savedTheme);
    }

    function setupBulkEdit() {
        const selectAllCheckbox = document.getElementById('select-all-checkbox');
        const partCheckboxes = document.querySelectorAll('.part-checkbox');

        if (selectAllCheckbox) {
            selectAllCheckbox.addEventListener('change', (e) => {
                partCheckboxes.forEach(checkbox => {
                    checkbox.checked = e.target.checked;
                });
            });
        }
    }

    function showAddToast(message) {
        const toastEl = document.getElementById('add-item-toast');
        if (!toastEl) return;
        document.getElementById('add-item-toast-body').textContent = message;
        const toast = bootstrap.Toast.getOrCreateInstance(toastEl);
        toast.show();
    }

    function setupBarcodeAutocomplete() {
        const input = document.getElementById('barcode');
        const resultsEl = document.getElementById('barcode-autocomplete-results');
        const qtyInput = document.getElementById('quantity');
        if (!input || !resultsEl) return;

        let debounceTimer = null;
        let currentItems = [];
        let activeIdx = -1;

        function hideDropdown() {
            resultsEl.style.display = 'none';
            resultsEl.innerHTML = '';
            currentItems = [];
            activeIdx = -1;
        }

        function selectItem(part) {
            input.value = part.barcode;
            hideDropdown();
            if (qtyInput) {
                qtyInput.focus();
                qtyInput.select();
            }
        }

        function updateActiveHighlight() {
            const buttons = resultsEl.querySelectorAll('.autocomplete-item');
            buttons.forEach((btn, idx) => {
                btn.classList.toggle('active', idx === activeIdx);
            });
        }

        function renderResults(parts) {
            currentItems = parts;
            activeIdx = -1;
            if (!parts.length) {
                hideDropdown();
                return;
            }
            resultsEl.innerHTML = parts.map((p, idx) => {
                const stock = p.stock_quantity !== null && p.stock_quantity !== undefined ? p.stock_quantity : 0;
                const stockClass = stock <= 0 ? 'bg-danger' : (p.reorder_level > 0 && stock <= p.reorder_level ? 'bg-warning text-dark' : 'bg-success');
                const thumbHtml = p.thumbnail
                    ? `<img src="/thumbnails/${encodeURIComponent(p.thumbnail)}" alt="" width="34" height="34" class="rounded object-fit-cover flex-shrink-0">`
                    : `<span class="d-inline-flex align-items-center justify-content-center rounded bg-body-secondary text-muted flex-shrink-0" style="width:34px;height:34px;"><i class="bi bi-box"></i></span>`;
                const locBadge = p.location ? `<span class="badge bg-body-secondary text-body border ms-1">${escapeHtml(p.location)}</span>` : '';
                return `
                    <button type="button" class="list-group-item list-group-item-action d-flex align-items-center gap-2 py-2 autocomplete-item" data-idx="${idx}">
                        ${thumbHtml}
                        <div class="flex-grow-1 text-start text-truncate">
                            <div class="fw-semibold text-truncate">${escapeHtml(p.description)}</div>
                            <div class="small text-muted text-truncate">
                                <code>${escapeHtml(p.barcode)}</code>${p.part_number ? ' &bull; ' + escapeHtml(p.part_number) : ''}${locBadge}
                            </div>
                        </div>
                        <span class="badge ${stockClass} flex-shrink-0">${stock} in stock</span>
                    </button>
                `;
            }).join('');
            resultsEl.style.display = 'block';
        }

        input.addEventListener('input', () => {
            const q = input.value.trim();
            clearTimeout(debounceTimer);
            if (q.length < 1) {
                hideDropdown();
                return;
            }
            debounceTimer = setTimeout(() => {
                fetch(`/api/parts/search?q=${encodeURIComponent(q)}`)
                    .then(r => r.json())
                    .then(renderResults)
                    .catch(() => hideDropdown());
            }, 150);
        });

        input.addEventListener('keydown', (e) => {
            if (resultsEl.style.display === 'none' || !currentItems.length) return;
            if (e.key === 'ArrowDown') {
                e.preventDefault();
                activeIdx = (activeIdx + 1) % currentItems.length;
                updateActiveHighlight();
            } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                activeIdx = (activeIdx - 1 + currentItems.length) % currentItems.length;
                updateActiveHighlight();
            } else if (e.key === 'Enter' && activeIdx >= 0) {
                e.preventDefault();
                e.stopImmediatePropagation();
                selectItem(currentItems[activeIdx]);
            } else if (e.key === 'Escape') {
                hideDropdown();
            }
        });

        resultsEl.addEventListener('mousedown', (e) => {
            const btn = e.target.closest('.autocomplete-item');
            if (!btn) return;
            e.preventDefault();
            const idx = parseInt(btn.dataset.idx, 10);
            if (currentItems[idx]) {
                selectItem(currentItems[idx]);
            }
        });

        document.addEventListener('click', (e) => {
            if (!resultsEl.contains(e.target) && e.target !== input) {
                hideDropdown();
            }
        });
    }

    function setupAjaxAddToList() {
        const form = document.getElementById('add-item-form');
        if (!form) return;

        form.addEventListener('submit', function(event) {
            event.preventDefault();

            const formData = new FormData(form);
            const barcode = formData.get('barcode');
            const quantity = formData.get('quantity');
            const add_as_separate = document.getElementById('add_as_separate').checked;

            fetch('/add_to_list', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    barcode: barcode,
                    quantity: quantity,
                    add_as_separate: add_as_separate
                }),
            })
            .then(response => response.json())
            .then(data => {
                const alertContainer = document.getElementById('alert-container');
                alertContainer.innerHTML = ''; // Clear previous alerts

                if (data.error) {
                    const errorDiv = document.createElement('div');
                    errorDiv.className = 'alert alert-danger';
                    errorDiv.textContent = data.error;
                    alertContainer.appendChild(errorDiv);
                } else {
                    lastPolledPayload = null;
                    pollList(); // Refresh the list
                    form.reset();
                    const dropdown = document.getElementById('barcode-autocomplete-results');
                    if (dropdown) dropdown.style.display = 'none';
                    const barcodeInput = document.getElementById('barcode');
                    if (barcodeInput) { barcodeInput.focus(); barcodeInput.select(); }
                    if (data.success) {
                        showAddToast('Quantity updated for ' + (data.description || barcode));
                    } else {
                        showAddToast('Added: ' + (data.description || barcode));
                    }
                }
            })
            .catch(error => {
                console.error('Error:', error);
                const alertContainer = document.getElementById('alert-container');
                alertContainer.innerHTML = '<div class="alert alert-danger">An unexpected error occurred.</div>';
            });
        });
    }

    function setupInlineListItemControls() {
        const table = document.getElementById('pick-list-table');
        if (!table) return;

        function updateQuantity(itemId, payload) {
            fetch(`/api/list_items/${itemId}/quantity`, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(payload),
            })
            .then(r => r.json())
            .then(data => {
                if (data.error) {
                    showAddToast(data.error);
                    return;
                }
                lastPolledPayload = null;
                pollList();
                if (data.deleted) {
                    showAddToast('Item removed from list.');
                }
            })
            .catch(err => console.error('Quantity update error:', err));
        }

        table.addEventListener('click', (e) => {
            const decBtn = e.target.closest('.qty-dec-btn');
            if (decBtn) {
                updateQuantity(decBtn.dataset.itemId, {delta: -1});
                return;
            }
            const incBtn = e.target.closest('.qty-inc-btn');
            if (incBtn) {
                updateQuantity(incBtn.dataset.itemId, {delta: 1});
                return;
            }
            const delBtn = e.target.closest('.delete-list-item-btn');
            if (delBtn) {
                const itemId = delBtn.dataset.itemId;
                fetch(`/api/list_items/${itemId}/delete`, {method: 'POST'})
                    .then(r => r.json())
                    .then(() => {
                        lastPolledPayload = null;
                        pollList();
                        showAddToast('Item removed from list.');
                    })
                    .catch(err => console.error('Delete error:', err));
            }
        });

        table.addEventListener('change', (e) => {
            const qtyInput = e.target.closest('.inline-qty-input');
            if (!qtyInput) return;
            const parsed = parseInt(qtyInput.value, 10);
            if (isNaN(parsed)) return;
            updateQuantity(qtyInput.dataset.itemId, {quantity: parsed});
        });
    }

    function renderListTable(items) {
        const tableBody = document.querySelector('#pick-list-table tbody');
        if (!tableBody) return;

        tableBody.innerHTML = '';

        if (items.length === 0) {
            tableBody.innerHTML = '<tr><td colspan="10" class="text-center text-muted py-4">No items in list.</td></tr>';
            applyCurrentThumbnailVisibility();
            return;
        }

        items.forEach(item => {
            const stock = item.stock_quantity !== null && item.stock_quantity !== undefined ? item.stock_quantity : 0;
            let stockBadge;
            if (stock < item.quantity) {
                stockBadge = `<span class="badge bg-danger" title="Insufficient stock for requested quantity">${stock} (Short)</span>`;
            } else if (item.reorder_level && item.reorder_level > 0 && stock <= item.reorder_level) {
                stockBadge = `<span class="badge bg-warning text-dark" title="At or below reorder level">${stock}</span>`;
            } else {
                stockBadge = `<span class="badge bg-success">${stock}</span>`;
            }

            const locationHtml = item.location
                ? `<span class="badge bg-body-secondary text-body border">${escapeHtml(item.location)}</span>`
                : '<span class="text-muted">&mdash;</span>';

            const newRow = document.createElement('tr');
            newRow.dataset.itemId = item.id;
            newRow.innerHTML = `
                <td class="thumbnail-col">${item.thumbnail ? `<img src="/thumbnails/${encodeURIComponent(item.thumbnail)}" alt="Thumbnail" width="80" class="rounded">` : ''}</td>
                <td><code>${escapeHtml(item.barcode)}</code></td>
                <td>${escapeHtml(item.description)}</td>
                <td><a href="/part/${item.part_id}?origin=index">${escapeHtml(item.part_number || 'View')}</a></td>
                <td>${locationHtml}</td>
                <td>${escapeHtml(item.uom || '')}</td>
                <td>${escapeHtml(item.supplier_name || '')}</td>
                <td>${stockBadge}</td>
                <td>
                    <div class="input-group input-group-sm" style="width: 118px;">
                        <button type="button" class="btn btn-outline-secondary qty-dec-btn" data-item-id="${item.id}" aria-label="Decrease quantity">-</button>
                        <input type="number" min="1" class="form-control text-center inline-qty-input" data-item-id="${item.id}" value="${item.quantity}" aria-label="Quantity for ${escapeHtml(item.barcode)}">
                        <button type="button" class="btn btn-outline-secondary qty-inc-btn" data-item-id="${item.id}" aria-label="Increase quantity">+</button>
                    </div>
                </td>
                <td class="text-nowrap">
                    <a href="/edit_list_item/${item.id}" class="btn btn-sm btn-outline-primary" aria-label="Edit" title="Edit"><i class="bi bi-pencil"></i></a>
                    <button type="button" class="btn btn-sm btn-outline-danger delete-list-item-btn" data-item-id="${item.id}" aria-label="Delete" title="Delete"><i class="bi bi-trash"></i></button>
                </td>
            `;
            tableBody.appendChild(newRow);
        });

        applyCurrentThumbnailVisibility();
    }

    function pollList() {
        const tableBody = document.querySelector('#pick-list-table tbody');
        if (!tableBody || !tableBody.dataset.activeListId) return;

        // Avoid interrupting the user while actively typing in an inline quantity field
        if (document.activeElement && document.activeElement.classList.contains('inline-qty-input')) {
            return;
        }

        const activeListId = tableBody.dataset.activeListId;

        fetch(`/api/lists/${activeListId}/items`)
            .then(response => response.json())
            .then(data => {
                const serialized = JSON.stringify(data);
                if (serialized !== lastPolledPayload) {
                    lastPolledPayload = serialized;
                    renderListTable(data);
                }
                const badge = document.getElementById('list-item-count-badge');
                if (badge) {
                    badge.textContent = data.length + (data.length === 1 ? ' item' : ' items');
                    badge.style.display = data.length > 0 ? '' : 'none';
                }
            })
            .catch(error => console.error('Polling error:', error));
    }

    function setupListPolling() {
        const tableBody = document.querySelector('#pick-list-table tbody');
        if (!tableBody || !tableBody.dataset.activeListId) return;

        pollList(); // Poll immediately on page load
        setInterval(pollList, 5000); // Poll every 5 seconds
    }

    function setupInlineStockEdit() {
        document.addEventListener('change', function(e) {
            const input = e.target.closest('.inline-stock-edit');
            if (!input) return;

            const partId = input.dataset.partId;
            const newStock = parseInt(input.value, 10);
            if (isNaN(newStock)) return;

            input.disabled = true;
            fetch(`/update_stock/${partId}`, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({stock_quantity: newStock})
            })
            .then(r => r.json())
            .then(data => {
                input.disabled = false;
                if (data.error) {
                    input.classList.add('is-invalid');
                } else {
                    input.classList.remove('is-invalid');
                    input.classList.add('is-valid');
                    setTimeout(() => input.classList.remove('is-valid'), 2000);
                }
            })
            .catch(() => {
                input.disabled = false;
                input.classList.add('is-invalid');
            });
        });
    }

    function setupGalleryDropZone() {
        const dropZone = document.getElementById('drop-zone');
        const fileInput = document.getElementById('files');
        const label = document.getElementById('drop-zone-label');
        if (!dropZone || !fileInput) return;

        dropZone.addEventListener('click', () => fileInput.click());

        dropZone.addEventListener('dragover', (e) => {
            e.preventDefault();
            dropZone.style.background = 'rgba(13, 110, 253, 0.08)';
        });

        dropZone.addEventListener('dragleave', () => {
            dropZone.style.background = '';
        });

        dropZone.addEventListener('drop', (e) => {
            e.preventDefault();
            dropZone.style.background = '';
            const files = e.dataTransfer.files;
            fileInput.files = files;
            label.textContent = files.length + ' file' + (files.length !== 1 ? 's' : '') + ' selected';
        });

        fileInput.addEventListener('change', () => {
            const count = fileInput.files.length;
            label.textContent = count + ' file' + (count !== 1 ? 's' : '') + ' selected';
        });
    }

    // Run on page load
    function setupImageModal() {
        const imageModal = document.getElementById('imageModal');
        if (imageModal) {
            imageModal.addEventListener('show.bs.modal', function (event) {
                const link = event.relatedTarget;
                const imageSrc = link.getAttribute('data-image-src');
                const modalImage = imageModal.querySelector('#modalImage');
                modalImage.src = imageSrc;
            });
        }
    }

    // Run on page load
    document.addEventListener('DOMContentLoaded', function() {
        setupTitleUpdates();
        setupThumbnailToggle();
        setupThemeSwitcher();
        setupBulkEdit();
        setupBarcodeAutocomplete();
        setupAjaxAddToList();
        setupInlineListItemControls();
        setupListPolling();
        setupImageModal();
        setupInlineStockEdit();
        setupGalleryDropZone();

        // Specific setup for index page
        if (document.getElementById('add-item-form')) {
            setupEnterKeyRedirect('add-item-form', 'barcode', 'quantity');
            const barcodeInput = document.getElementById('barcode');
            if(barcodeInput) {
                barcodeInput.focus();
            }
        }
    });
})();

