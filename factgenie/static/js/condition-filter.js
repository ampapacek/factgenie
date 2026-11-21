// Condition filter (M8): the rows of a condition builder, driven by the
// schema of /browse/query/schema.
//
// const filter = ConditionFilter.create(container, { schema, onChange, conditions });
// filter.getConditions();      // complete conditions: [{ field, op, value, sliderLabel, spanGroup }]
// filter.setConditions(list);  // replaces the rows; no onChange
// filter.setSchema(schema);    // returns the conditions the new schema cannot hold; no onChange
// filter.clear();              // one empty row; no onChange
//
// onChange(conditions) fires on edits by the user only. A choice field (and
// the slider label) is a select of the schema's options plus "Other...", which
// shows an input for a typed value. Match mode, apply, URL and persistence
// belong to the page.
const ConditionFilter = (() => {
    const VALUELESS_OPS = ['missing', 'not_missing'];
    const OTHER = '__other__';
    const NEW_GROUP = '__new__';

    function el(doc, tag, attrs = {}, children = []) {
        const element = doc.createElement(tag);
        Object.entries(attrs).forEach(([name, value]) => {
            if (name === 'text') {
                element.textContent = value;
            } else if (name === 'className') {
                element.className = value;
            } else {
                element.setAttribute(name, value);
            }
        });
        children.forEach(child => element.append(child));
        return element;
    }

    function option(doc, value, label) {
        const opt = el(doc, 'option', { value: String(value), text: String(label ?? value) });
        return opt;
    }

    function normalize(condition) {
        return {
            field: String(condition?.field ?? ''),
            op: String(condition?.op ?? ''),
            value: String(condition?.value ?? ''),
            sliderLabel: String(condition?.sliderLabel ?? ''),
            spanGroup: String(condition?.spanGroup ?? ''),
        };
    }

    function isComplete(condition, field) {
        if (!field || !condition.op || !(field.ops || []).some(op => op.name === condition.op)) {
            return false;
        }
        if (field.kind === 'number' && !condition.sliderLabel.trim()) {
            return false;
        }
        return VALUELESS_OPS.includes(condition.op) || condition.value.trim() !== '';
    }

    function create(container, { schema = { fields: [] }, onChange = null, conditions = [] } = {}) {
        const root = container && container.jquery ? container.get(0) : container;
        const doc = root.ownerDocument;
        let currentSchema = schema || { fields: [] };

        root.classList.add('condition-filter');
        const list = el(doc, 'div', { className: 'condition-filter-rows d-flex flex-column gap-2' });
        const addButton = el(doc, 'button', {
            type: 'button',
            className: 'btn btn-sm btn-outline-secondary condition-filter-add mt-2',
            text: 'Add condition',
        });
        root.replaceChildren(list, addButton);

        const fieldOf = name => (currentSchema.fields || []).find(f => f.name === name) || null;
        const rows = () => Array.from(list.querySelectorAll('.condition-filter-row'));
        const updateAddButton = () => {
            addButton.disabled = rows().some(row => {
                const condition = readRow(row);
                return !isComplete(condition, fieldOf(condition.field));
            });
            addButton.title = addButton.disabled ? 'Fill in the conditions above first' : '';
        };
        const changed = () => {
            updateAddButton();
            if (onChange) {
                onChange(api.getConditions());
            }
        };

        // A select of known values plus "Other..." and an input for a typed value.
        function selectWithOther(className, values, placeholder, selected) {
            const wrap = el(doc, 'div', { className: `condition-filter-choice ${className} d-flex flex-column gap-1` });
            const select = el(doc, 'select', { className: 'form-select form-select-sm condition-filter-choice-select' });
            select.append(option(doc, '', placeholder));
            values.forEach(v => select.append(option(doc, v.value, v.label)));
            select.append(option(doc, OTHER, 'Other...'));
            const input = el(doc, 'input', {
                className: 'form-control form-control-sm condition-filter-choice-input',
                type: 'search',
                placeholder: 'Type a value...',
            });
            const known = values.some(v => String(v.value) === selected);
            select.value = known ? selected : selected ? OTHER : '';
            input.value = known ? '' : selected;
            const sync = () => {
                input.hidden = select.value !== OTHER;
            };
            select.addEventListener('change', sync);
            sync();
            wrap.append(select, input);
            return wrap;
        }

        function choiceValue(wrap) {
            if (!wrap) {
                return '';
            }
            const select = wrap.querySelector('.condition-filter-choice-select');
            return select.value === OTHER ? wrap.querySelector('.condition-filter-choice-input').value : select.value;
        }

        function usedGroups() {
            const groups = new Set([1]);
            rows().forEach(row => {
                const group = Number(row.dataset.spanGroup);
                if (Number.isInteger(group) && group > 0) {
                    groups.add(group);
                }
            });
            return Array.from(groups).sort((a, b) => a - b);
        }

        // The group selector shows only with two or more span conditions: with one there is nothing to group.
        function refreshGroups() {
            const selects = rows().map(row => row.querySelector('.condition-filter-group')).filter(Boolean);
            const shown = selects.length >= 2;
            if (!shown) {
                rows().forEach(row => {
                    if (row.dataset.spanGroup) {
                        row.dataset.spanGroup = '1';
                    }
                });
            }
            const groups = usedGroups();
            rows().forEach(row => {
                const select = row.querySelector('.condition-filter-group');
                if (!select) {
                    return;
                }
                select.style.display = shown ? '' : 'none';
                select.replaceChildren(...groups.map(g => option(doc, g, `Group ${g}`)), option(doc, NEW_GROUP, 'New group'));
                select.value = row.dataset.spanGroup || '1';
            });
        }

        function renderControls(row, condition) {
            const field = fieldOf(row.querySelector('.condition-filter-field').value);
            row.dataset.field = field ? field.name : '';
            const opSelect = row.querySelector('.condition-filter-op');
            const previousOp = condition.op || opSelect.value;
            opSelect.replaceChildren(...(field?.ops || []).map(op => option(doc, op.name, op.label)));
            if ((field?.ops || []).some(op => op.name === previousOp)) {
                opSelect.value = previousOp;
            }

            const wrap = row.querySelector('.condition-filter-value');
            wrap.replaceChildren();
            if (!field) {
                return;
            }
            if (field.kind === 'choice' || field.kind === 'state') {
                wrap.append(selectWithOther('condition-filter-value-choice', field.options || [], `Select ${field.label.toLowerCase()}...`, condition.value));
            } else if (field.kind === 'number') {
                const labels = (field.labels || []).map(label => ({ value: label, label }));
                const number = el(doc, 'input', {
                    className: 'form-control form-control-sm condition-filter-number',
                    type: 'number',
                    step: 'any',
                });
                number.value = condition.value;
                wrap.append(selectWithOther('condition-filter-slider-label', labels, 'Select slider...', condition.sliderLabel), number);
            } else {
                const input = el(doc, 'input', { className: 'form-control form-control-sm condition-filter-text', type: 'search' });
                input.value = condition.value;
                wrap.append(input);
            }
            if (field.span) {
                const group = el(doc, 'select', { className: 'form-select form-select-sm condition-filter-group', title: 'Span group' });
                row.dataset.spanGroup = String(Math.max(1, parseInt(condition.spanGroup, 10) || 1));
                wrap.append(group);
            } else {
                delete row.dataset.spanGroup;
            }
            updateDisabled(row);
        }

        function updateDisabled(row) {
            const valueless = VALUELESS_OPS.includes(row.querySelector('.condition-filter-op').value);
            row.querySelectorAll('.condition-filter-text, .condition-filter-number, .condition-filter-value-choice select, .condition-filter-value-choice input').forEach(input => {
                input.disabled = valueless;
            });
        }

        function readRow(row) {
            const field = fieldOf(row.querySelector('.condition-filter-field').value);
            const condition = {
                field: field ? field.name : '',
                op: row.querySelector('.condition-filter-op').value,
                value: '',
                sliderLabel: '',
                spanGroup: '',
            };
            if (!field) {
                return condition;
            }
            if (field.kind === 'choice' || field.kind === 'state') {
                condition.value = choiceValue(row.querySelector('.condition-filter-value-choice'));
            } else if (field.kind === 'number') {
                condition.value = row.querySelector('.condition-filter-number').value;
                condition.sliderLabel = choiceValue(row.querySelector('.condition-filter-slider-label'));
            } else {
                condition.value = row.querySelector('.condition-filter-text').value;
            }
            if (VALUELESS_OPS.includes(condition.op)) {
                condition.value = '';
            }
            if (field.span) {
                condition.spanGroup = row.dataset.spanGroup || '1';
            }
            return condition;
        }

        function addRow(condition = {}) {
            condition = normalize(condition);
            const fieldSelect = el(doc, 'select', { className: 'form-select form-select-sm condition-filter-field' });
            (currentSchema.fields || []).forEach(f => fieldSelect.append(option(doc, f.name, f.label)));
            const opSelect = el(doc, 'select', { className: 'form-select form-select-sm condition-filter-op' });
            const remove = el(doc, 'button', {
                type: 'button',
                className: 'btn btn-sm btn-outline-secondary condition-filter-remove',
                title: 'Remove condition',
                text: '×',
            });
            const row = el(doc, 'div', { className: 'condition-filter-row d-flex flex-wrap gap-2 align-items-start' }, [
                fieldSelect,
                opSelect,
                el(doc, 'div', { className: 'condition-filter-value d-flex flex-wrap gap-2' }),
                remove,
            ]);
            list.append(row);
            fieldSelect.value = fieldOf(condition.field) ? condition.field : (currentSchema.fields || [])[0]?.name || '';
            renderControls(row, fieldSelect.value === condition.field ? condition : normalize({}));

            fieldSelect.addEventListener('change', () => {
                renderControls(row, normalize({}));
                refreshGroups();
                changed();
            });
            opSelect.addEventListener('change', () => {
                updateDisabled(row);
                changed();
            });
            row.addEventListener('input', event => {
                if (event.target.matches('input')) {
                    changed();
                }
            });
            row.addEventListener('change', event => {
                const target = event.target;
                if (target.matches('.condition-filter-group')) {
                    row.dataset.spanGroup = target.value === NEW_GROUP ? String(Math.max(...usedGroups()) + 1) : target.value;
                    refreshGroups();
                    changed();
                } else if (target.matches('.condition-filter-choice-select')) {
                    changed();
                }
            });
            remove.addEventListener('click', () => {
                row.remove();
                if (!rows().length) {
                    addRow();
                }
                refreshGroups();
                changed();
            });
            return row;
        }

        function replaceRows(conditions) {
            list.replaceChildren();
            (conditions || []).forEach(condition => addRow(condition));
            if (!rows().length) {
                addRow();
            }
            refreshGroups();
            updateAddButton();
        }

        addButton.addEventListener('click', () => {
            addRow();
            refreshGroups();
            changed();
        });

        const api = {
            getConditions() {
                return rows()
                    .map(readRow)
                    .filter(condition => isComplete(condition, fieldOf(condition.field)));
            },
            setConditions(conditions) {
                replaceRows((conditions || []).map(normalize));
            },
            setSchema(newSchema) {
                const kept = [];
                const dropped = [];
                const before = api.getConditions();
                currentSchema = newSchema || { fields: [] };
                before.forEach(condition => {
                    (isComplete(condition, fieldOf(condition.field)) ? kept : dropped).push(condition);
                });
                replaceRows(kept);
                return dropped;
            },
            clear() {
                replaceRows([]);
            },
        };

        replaceRows((conditions || []).map(normalize));
        return api;
    }

    return { create, isComplete, normalize };
})();

if (typeof module !== 'undefined' && module.exports) {
    module.exports = { ConditionFilter };
}
