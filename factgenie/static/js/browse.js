var current_example_idx = 0;
var current_example_id = null;
var selected_columns = [];
var current_columns = new Map();
var collapsed_boxes = [];
// the setups whose whole row of outputs is collapsed; kept between examples, cleared on a dataset or split change
var collapsed_setups = new Set();
// the campaigns of the open dataset and split the viewer chose to see (AnnotatorColumns.campaignChoice)
var campaignChoice = AnnotatorColumns.campaignChoice([]);
const DEFAULT_SPLIT_SIZES = [50, 50];
const SPLIT_STORAGE_KEY = "factgenie:panels:browse";

var splitInstance = PanelDivider.create('#centerpanel', '#rightpanel', {
    sizes: DEFAULT_SPLIT_SIZES,
    storageKey: SPLIT_STORAGE_KEY,
});

// Rendered/Raw view of the outputs, remembered per browser. "Rendered" uses
// the dataset's output_format and citation_display (see
// SpanRenderers.settings); "Raw" shows the text as stored. Datasets without
// a rendered view have no switch.
const OUTPUT_VIEW_STORAGE_KEY = "factgenie.browse.outputView";

function loadOutputView() {
    try {
        return localStorage.getItem(OUTPUT_VIEW_STORAGE_KEY) === "raw" ? "raw" : "rendered";
    } catch {
        return "rendered";
    }
}

var outputView = loadOutputView();

function currentDatasetSettings() {
    return SpanRenderers.settings(datasets?.[$("#dataset-select").val()]);
}

// Renderer options for the output boxes: { format, citations }.
function currentRenderOptions() {
    const settings = currentDatasetSettings();
    if (outputView === "raw" || !settings.hasRenderedView) {
        return { format: "plain", citations: null };
    }
    return { format: settings.format, citations: settings.citations };
}

function updateOutputViewToggle() {
    const button = $("#toggle-output-view-btn");
    button.closest(".page-item").toggle(currentDatasetSettings().hasRenderedView);
    button.find("small").text(outputView === "raw" ? "Show rendered outputs" : "Show raw outputs");
}

// Citation superscripts point to the sources in the input panel.
CitationSources.use(CitationSources.inputPanel("#examplearea"));

$(document).on("click", ".out-placeholder .citation", function (event) {
    event.preventDefault();
    event.stopPropagation();
    const output = $(this).closest(".out-placeholder").data("output") ?? null;
    CitationSources.show(String($(this).attr("data-label")), { output });
});

function toggleOutputView() {
    outputView = outputView === "raw" ? "rendered" : "raw";
    try {
        localStorage.setItem(OUTPUT_VIEW_STORAGE_KEY, outputView);
    } catch {
        // the choice then lasts only for this page
    }
    updateOutputViewToggle();
    if (window.generated_outputs) {
        createOutputBoxes(window.generated_outputs);
        showSelectedCampaigns();
        updateDisplayedAnnotations();
        drawHighlights(-1);
    }
}

let initialLoadDone = false;

function dismissNotice() {
    // the notice belongs to the page that was asked for; it goes away when the viewer opens something else
    // (not during the first load, which only shows the first dataset in place of the one that was refused)
    if (initialLoadDone) {
        $("#browse-notice").remove();
    }
}

function changeDataset() {
    dismissNotice();
    collapsed_setups.clear();
    $("#dataset-spinner").show();
    const dataset = $('#dataset-select').val();

    // set available splits in #split-select
    $('#split-select').empty();
    for (const split of datasets[dataset].splits) {
        $('#split-select').append(`<option value="${split}">${split}</option>`);
    }
    const split = $('#split-select').val();

    current_example_idx = 0;
    fetchExample(dataset, split, current_example_idx);
    showPageNumber(current_example_idx);
}

function changeSplit() {
    dismissNotice();
    collapsed_setups.clear();
    $("#dataset-spinner").show();
    const dataset = $('#dataset-select').val();
    const split = $('#split-select').val();

    const open = (example_idx) => {
        current_example_idx = example_idx;
        fetchExample(dataset, split, current_example_idx);
        showPageNumber(current_example_idx);
    };
    // keep the same example when the other split has one with the same ID, else start at the first
    if (current_example_id === null) {
        open(0);
        return;
    }
    $.get(`${url_prefix}/browse/find_example`, { dataset: dataset, split: split, example_id: current_example_id })
        .done((data) => open(data.example_idx ?? 0))
        .fail(() => open(0));
}

function changeExample(dataset, split, example_idx) {
    dismissNotice();
    $("#dataset-spinner").show();
    $('#dataset-select').val(dataset);
    $('#split-select').empty();
    for (const split of datasets[dataset].splits) {
        $('#split-select').append(`<option value="${split}">${split}</option>`);
    }
    $('#split-select').val(split);
    current_example_idx = example_idx;
    fetchExample(dataset, split, example_idx);
    showPageNumber(example_idx);
}


// A column ID ("<campaign>/<key>") is data: it is never put into a selector. Where an element ID is needed it is
// made of word characters only.
function columnDomId(columnId) {
    return columnId.replace(/[^A-Za-z0-9_-]/g, (c) => `_${c.charCodeAt(0).toString(16)}`);
}

function boxesOf(setup_id, column_id) {
    return $(".output-box").filter(function () {
        return $(this).attr("data-setup-id") === setup_id && $(this).attr("data-ann-col") === column_id;
    });
}

// What the badge of an annotator column says: the pencil for a person, "LLM" for a model.
function columnBadge(column) {
    const badge = $("<span>", { class: "small ann-badge" });
    if (column.kind === "llm") {
        badge.append($("<span>", { class: "badge text-bg-secondary me-1" }).text("LLM"));
    } else {
        badge.append($("<i>", { class: "fa fa-pencil me-1" }));
    }
    badge.append($("<span>", { class: "ann-label", "data-ann-col-id": column.id }).text(AnnotatorColumns.text(column)));
    return badge;
}

function permalinkButton(setup_id, columnId) {
    return $("<button>", { class: "btn btn-link p-0 text-muted permalink-btn", title: "Copy permalink to clipboard" })
        .attr("data-setup-id", setup_id)
        .attr("data-ann-col", columnId)
        .append($("<i>", { class: "fa fa-link" }));
}

// One output box. An annotator's box has a header on the left: the campaign (shown only when the box is the one box
// of its campaign on the row, see updateCampaignBlocks), the annotator and the permalink; clicking the header
// collapses the box. The plain output has no header: its setup line names it and holds its permalink.
function createOutputBox(content, exampleLevelFields, column, setup_id) {
    const columnId = column === null ? "original" : column.id;
    const domId = column === null ? "original" : columnDomId(column.id);
    const card = $("<div>", { class: `card output-box generated-output-box box-${setup_id}` })
        .attr("data-setup-id", setup_id)
        .attr("data-ann-col", columnId);

    const cardBody = $("<div>", { class: "card-body show", id: `out-${setup_id}-${domId}`, "aria-expanded": "true" });
    if (column !== null) {
        const boxCampaign = $("<span>", { class: "box-campaign" })
            .append(campaignHeading(column.campaign_id, ""), $("<span>", { class: "text-muted" }).text("\u203a"))
            .hide();
        const header = $("<div>", { class: "d-flex align-items-center flex-wrap gap-2" })
            .append(boxCampaign, columnBadge(column), permalinkButton(setup_id, columnId));
        card.append($("<div>", { class: "card-header card-header-collapse small", "data-bs-toggle": "collapse", "data-bs-target": `#out-${setup_id}-${domId}` }).append(header));
    }
    cardBody.append($("<div>", { class: column === null ? "card-text" : "card-text mt-2" }).html(content));
    card.append(cardBody);

    if (exampleLevelFields !== null) {
        cardBody.append(exampleLevelFields);
    }

    return card;
}

function generatePermalink(setup_id, column_id) {
    const dataset = $('#dataset-select').val();
    const split = $('#split-select').val();
    const example_idx = current_example_idx;

    let permalink = `${window.location.origin}${url_prefix}/browse?dataset=${dataset}&split=${split}&example_idx=${example_idx}&setup_id=${setup_id}`;

    if (column_id !== "original") {
        permalink += `&ann_campaign=${encodeURIComponent(column_id)}`;
    }

    return permalink;
}

function fallbackCopyTextToClipboard(text) {
    const textArea = document.createElement("textarea");
    textArea.value = text;

    // Avoid scrolling to bottom
    textArea.style.top = "0";
    textArea.style.left = "0";
    textArea.style.position = "fixed";

    document.body.appendChild(textArea);
    textArea.focus();
    textArea.select();

    try {
        const successful = document.execCommand('copy');
        if (successful) {
            console.log('Fallback: Copying text command was successful');
            return true;
        } else {
            console.log('Fallback: Copying text command was unsuccessful');
            return false;
        }
    } catch (err) {
        console.error('Fallback: Oops, unable to copy', err);
        return false;
    } finally {
        document.body.removeChild(textArea);
    }
}

function setColumnButton(button, on) {
    button.toggleClass("active", on).toggleClass("btn-primary", on).toggleClass("btn-outline-primary", !on);
}

// Re-writes every annotator label on the page (buttons and box headers) for the current names setting.
function relabelColumns() {
    $(".btn-ann-select").each(function () {
        const column = current_columns.get($(this).attr("data-ann"));
        if (column) {
            $(this).text(AnnotatorColumns.text(column));
        }
    });
    $(".ann-label").each(function () {
        const column = current_columns.get($(this).attr("data-ann-col-id"));
        if (column) {
            $(this).text(AnnotatorColumns.text(column));
        }
    });
}

function toggleNames() {
    AnnotatorColumns.setShowNames(!AnnotatorColumns.showNames());
    updateCampaignBlocks();
    $("#toggle-names-btn small").text(AnnotatorColumns.showNames() ? "Show aliases" : "Show annotator IDs");
    relabelColumns();
    relabelFilter();
}

function createOutputBoxes(generated_outputs) {
    // clear the output area
    $("#outputarea").empty();

    // sort outputs by setup id
    generated_outputs.sort(function (a, b) {
        return a.setup_id.localeCompare(b.setup_id);
    });

    // one column (and one button) per annotator
    const columns = AnnotatorColumns.build(generated_outputs);
    current_columns = new Map(columns.map((column) => [column.id, column]));

    const groups = AnnotatorColumns.groupByCampaign(columns);

    const selectBox = $("#annotations-select");
    selectBox.empty();

    // the campaigns side by side, each with its ID above the buttons of its columns
    for (const group of groups) {
        const group_div = $("<div>", { class: "ann-campaign-group" })
            .attr("data-campaign", group.campaign_id)
            .append(campaignHeading(group.campaign_id, "ann-campaign-heading"));
        const row = $("<div>", { class: "d-flex flex-wrap gap-1" }).appendTo(group_div);
        for (const column of group.columns) {
            const button = $("<button>", { type: "button", class: "btn btn-sm btn-outline-primary btn-ann-select" })
                .attr("data-ann", column.id)
                .text(AnnotatorColumns.text(column));
            button.on("click", function () {
                setColumnButton($(this), !$(this).hasClass("active"));
                updateDisplayedAnnotations();
            });
            row.append(button);
        }
        selectBox.append(group_div);
    }
    if (columns.length > 0) {
        $("#setuparea").show();
    } else {
        $("#setuparea").hide();
    }

    // a permalink naming a column this example does not have (also an old one) selects the default
    if (window.highlight_ann_campaign && !current_columns.has(window.highlight_ann_campaign)) {
        window.highlight_ann_campaign = null;
    }

    // add the annotated outputs
    for (const output of generated_outputs) {
        const setup_id = output.setup_id;
        setupLine(setup_id).appendTo("#outputarea");
        var groupDiv = $('<div>', { class: `output-group box-${output.setup_id} d-inline-flex gap-2` }).attr("data-setup-id", setup_id);
        groupDiv.appendTo("#outputarea");

        const plain_output = getAnnotatedOutput(output, "original", null);
        card = createOutputBox(plain_output, null, null, output.setup_id);
        card.appendTo(groupDiv);

        // the plain output first, then one wrapper per campaign with its ID and the boxes of its columns
        for (const group of groups) {
            // the campaign ID above its boxes, when it has more than one on the row
            const heading = $("<div>", { class: "output-campaign-heading small text-muted" }).append(
                campaignHeading(group.campaign_id, "")
            );
            const wrapper = $("<div>", { class: "output-campaign" })
                .attr("data-campaign", group.campaign_id)
                .append(heading);
            const boxes = $("<div>", { class: "output-campaign-boxes" }).appendTo(wrapper);
            wrapper.appendTo(groupDiv);

            for (const column of group.columns) {
                const annotations = AnnotatorColumns.annotationOf(output, column);

                const annotated_output = getAnnotatedOutput(output, columnDomId(column.id), annotations);
                const exampleLevelFields = getExampleLevelFields(annotations);

                card = createOutputBox(annotated_output, exampleLevelFields, column, output.setup_id);
                if (!annotations || annotations.state === "skipped") {
                    // no record of this annotator for this output, or a skip: the box would only repeat the plain
                    // output, so it never shows and the annotator is named on the setup line
                    card.attr("data-empty", annotations ? "skipped" : "missing");
                    if (annotations?.skip_reason) {
                        card.attr("data-skip-reason", annotations.skip_reason);
                    }
                }
                card.appendTo(boxes);
                card.hide();
            }
        }
    }
}

// The campaign blocks of every output row after a selection change. A block shows when one of its columns has a box
// here. With one box its ID moves into that box's header; with more it stands above them. Selected annotators with
// no record on this output, or who skipped it, have no box: they are named on the setup line, by campaign. A block
// takes a share of the row by its number of boxes, at least 18rem each plus the gaps, the padding and the line, as
// #outputarea .output-box asks.
function updateCampaignBlocks(shownIds) {
    const selected = new Set(shownIds ?? AnnotatorColumns.shownColumnIds(Array.from(current_columns.values()), selected_columns, campaignChoice));
    const rowNotes = new Map(); // setup ID -> {missing: [[campaign, names]], skipped: [...]}
    $("#outputarea .output-campaign").each(function () {
        const boxes = $(this).find(".output-box").toArray();
        const shown = boxes.filter((box) => box.style.display !== "none");
        const setup_id = $(this).closest(".output-group").attr("data-setup-id");
        const campaign_id = $(this).attr("data-campaign");
        // an output no annotator of the campaign has a record of was not part of it (e.g. a reference output):
        // nobody is named as missing there
        const inCampaign = boxes.some((box) => box.getAttribute("data-empty") !== "missing");
        for (const kind of inCampaign ? ["missing", "skipped"] : ["skipped"]) {
            const names = boxes
                .filter((box) => box.getAttribute("data-empty") === kind && selected.has(box.getAttribute("data-ann-col")))
                .map((box) => ({ column: current_columns.get(box.getAttribute("data-ann-col")), reason: box.getAttribute("data-skip-reason") }))
                .filter((entry) => entry.column);
            if (names.length) {
                if (!rowNotes.has(setup_id)) {
                    rowNotes.set(setup_id, { missing: [], skipped: [] });
                }
                rowNotes.get(setup_id)[kind].push([campaign_id, names]);
            }
        }
        const merged = shown.length === 1;
        $(this).children(".output-campaign-heading").toggle(!merged);
        $(this).find(".box-campaign").each(function () {
            $(this).toggle(merged && $(this).closest(".output-box")[0] === shown[0]);
        });
        const n = Math.max(shown.length, 1);
        $(this).toggle(shown.length > 0).css({ "flex-grow": n, "min-width": `calc(${n} * 18rem + ${n} * 0.5rem + 2px)` });
    });
    // with one campaign shown, its ID after every name would say nothing
    const shownCampaigns = new Set(
        Array.from(current_columns.values())
            .map((column) => column.campaign_id)
            .filter((campaign_id) => AnnotatorColumns.campaignShown(campaignChoice, campaign_id))
    );
    const withCampaign = shownCampaigns.size > 1;
    $("#outputarea .setup-line").each(function () {
        const notes = rowNotes.get($(this).attr("data-setup-id"));
        const note = $(this).find(".setup-empty-note");
        // a filter match marked on a name (a skipped record) stays marked when the note is written again
        const marked = new Map(note.find(".setup-note-name").toArray()
            .filter((name) => name.classList.contains(MatchHighlights.KIND_CLASSES.box))
            .map((name) => [name.getAttribute("data-ann-col"), name.classList.contains(MatchHighlights.FOCUS_CLASS)]));
        note.empty();
        if (notes) {
            setupNote(note, "not annotated by", notes.missing, withCampaign);
            setupNote(note, "skipped by", notes.skipped, withCampaign);
        }
        note.find(".setup-note-name").each(function () {
            const column = this.getAttribute("data-ann-col");
            if (marked.has(column)) {
                this.classList.add(MatchHighlights.KIND_CLASSES.box);
                this.classList.toggle(MatchHighlights.FOCUS_CLASS, marked.get(column));
            }
        });
    });
    updateCollapsedSetups();
}

// "· <label>: Paris, Tokyo (campaign-a); Tokyo (campaign-b)", without the campaigns when `withCampaign` is false;
// a skip reason is the tooltip of its annotator's name.
function setupNote(note, label, byCampaign, withCampaign) {
    if (!byCampaign.length) {
        return;
    }
    note.append(document.createTextNode(` \u00b7 ${label}: `));
    byCampaign.forEach(([campaign_id, names], i) => {
        if (i > 0) {
            note.append(document.createTextNode("; "));
        }
        names.forEach((entry, j) => {
            if (j > 0) {
                note.append(document.createTextNode(", "));
            }
            const name = $("<span>", { class: "setup-note-name" }).attr("data-ann-col", entry.column.id).text(AnnotatorColumns.text(entry.column));
            if (entry.reason) {
                name.addClass("skip-reason").attr("title", entry.reason);
            }
            note.append(name);
        });
        if (withCampaign) {
            note.append(document.createTextNode(` (${campaign_id})`));
        }
    });
}

// The line above the row of one output: a chevron and the setup ID, which collapse or open every column of the row,
// then the annotators selected with nothing on this output, and the permalink of the plain output. A box's own
// header collapses that box only.
function setupLine(setup_id) {
    return $("<div>", { class: "setup-line small text-muted d-flex align-items-baseline gap-1", title: "Collapse or show all columns of this output" })
        .attr("data-setup-id", setup_id)
        .append(
            $("<i>", { class: "fa fa-chevron-down setup-line-chevron" }),
            $("<span>", { class: "output-setup-id fw-semibold" }).text(setup_id),
            $("<span>", { class: "setup-empty-note" }),
            // a wrapper, as .permalink-btn clears its own margins
            $("<span>", { class: "ms-auto" }).append(permalinkButton(setup_id, "original"))
        )
        .on("click", () => setSetupCollapsed(setup_id, !collapsed_setups.has(setup_id)));
}

// Hides the row of each collapsed setup; its line stays, with the chevron pointing right.
function updateCollapsedSetups() {
    $("#outputarea .output-group").each(function () {
        $(this).toggleClass("setup-collapsed", collapsed_setups.has($(this).attr("data-setup-id")));
    });
    $("#outputarea .setup-line").each(function () {
        const collapsed = collapsed_setups.has($(this).attr("data-setup-id"));
        $(this).toggleClass("collapsed", collapsed);
        $(this).find(".setup-line-chevron").toggleClass("fa-chevron-down", !collapsed).toggleClass("fa-chevron-right", collapsed);
    });
}

function setSetupCollapsed(setup_id, collapsed) {
    if (collapsed) {
        collapsed_setups.add(setup_id);
    } else {
        collapsed_setups.delete(setup_id);
    }
    updateCollapsedSetups();
    updateColumnsHint();
}

// The ID of a campaign above its columns, cut by CSS when long (in full in the tooltip).
function campaignHeading(campaign_id, extraClass) {
    return $("<span>", { class: `small text-muted campaign-heading ${extraClass}`, title: campaign_id }).text(campaign_id);
}

// The checkboxes of the campaigns of the dataset and split, shown when there are two or more.
function renderCampaignSelect() {
    const area = $("#campaign-select-area");
    const box = $("#campaign-select").empty();
    if (campaignChoice.all.length < 2) {
        area.hide();
        return;
    }
    const lastChecked = campaignChoice.checked.length === 1;
    campaignChoice.all.forEach((campaign_id, i) => {
        const checked = campaignChoice.checked.includes(campaign_id);
        const input = $("<input>", { type: "checkbox", class: "form-check-input", id: `campaign-check-${i}` })
            .prop("checked", checked)
            // the last checked campaign cannot be unchecked
            .prop("disabled", checked && lastChecked)
            .on("change", function () {
                changeCampaign(campaign_id, this.checked);
            });
        const label = $("<label>", { class: "form-check-label small campaign-heading", for: `campaign-check-${i}`, title: campaign_id }).text(campaign_id);
        box.append($("<div>", { class: "form-check form-check-inline me-0" }).append(input, label));
    });
    area.show();
}

// One checkbox changed: the columns of the campaigns left out hide, and the filter searches the chosen campaigns only.
function changeCampaign(campaign_id, on) {
    campaignChoice = AnnotatorColumns.toggleCampaign(campaignChoice, campaign_id, on);
    renderCampaignSelect();
    if (window.generated_outputs) {
        showSelectedCampaigns();
        updateDisplayedAnnotations();
        drawHighlights(-1);
    }
    reloadFilter(currentDataset(), currentSplit());
}

function highlightSetup() {
    // Remove any previous highlighting
    $(".output-box").removeClass('border border-primary border-2');
    $(".output-group").css({ animation: 'none' });

    // If no highlight parameters are set, exit early
    if (!window.highlight_setup_id) {
        return;
    }
    if (collapsed_setups.has(window.highlight_setup_id)) {
        setSetupCollapsed(window.highlight_setup_id, false);
    }

    // Get all output groups that match the highlighted setup_id
    const matchingGroups = $(`.output-group.box-${window.highlight_setup_id}`);

    // Apply animation to matching groups
    matchingGroups.css({ animation: 'jump-out 0.5s ease' });

    if (window.highlight_ann_campaign) {
        // If both setup_id and campaign are highlighted, highlight that specific box; a link with a filter only opens
        // the column: its matches are marked and focused instead (focusOnLoad)
        const specificBox = boxesOf(window.highlight_setup_id, window.highlight_ann_campaign);
        const focusesMatch = focusOnLoad;
        if (!focusesMatch) {
            specificBox.addClass('border border-primary border-2');
        }

        // Make sure the highlighted campaign is visible if not already
        if (!specificBox.is(":visible")) {
            // Add this campaign to selected campaigns if not already there
            if (!selected_columns.includes(window.highlight_ann_campaign)) {
                $(".btn-ann-select").filter(function () {
                    return $(this).attr("data-ann") === window.highlight_ann_campaign;
                }).each(function () {
                    setColumnButton($(this), true);
                });
                selected_columns.push(window.highlight_ann_campaign);
                updateDisplayedAnnotations();
            }
        }

        // Scroll to the specific highlighted box after a brief delay to ensure it's visible
        setTimeout(function () {
            if (focusesMatch) {
                return;
            }
            if (specificBox.is(":visible")) {
                specificBox[0].scrollIntoView({
                    behavior: 'smooth',
                    block: 'center'
                });
            }
        }, 100);
    } else {
        // If only setup_id is highlighted, highlight all boxes with that setup_id that are currently visible
        const visibleBoxes = $(`.output-box.box-${window.highlight_setup_id}:visible`);
        visibleBoxes.addClass('border border-primary border-2');

        // Scroll to the first visible highlighted box
        if (visibleBoxes.length > 0) {
            setTimeout(function () {
                visibleBoxes[0].scrollIntoView({
                    behavior: 'smooth',
                    block: 'center'
                });
            }, 100);
        }
    }
}

function fetchExample(dataset, split, example_idx) {
    // the instructions belong to the dataset and split, not to the example
    const scope = JSON.stringify([dataset, split]);
    if (scope !== browseInstructionsScope) {
        browseInstructionsScope = scope;
        loadBrowseInstructions(dataset, split);
    }
    ensureFilterScope(dataset, split);
    // change the URL so that it shows the permalink (and the applied filter)
    const newUrl = browseUrl(dataset, split, example_idx);

    // the check prevents being stuck at the same URL
    if (!window.location.href.includes(newUrl)) {
        history.pushState(null, '', newUrl);
    }
    $.get(`${url_prefix}/example`, {
        "dataset": dataset,
        "example_idx": example_idx,
        "split": split,
    }, function (data) {
        if (data.error !== undefined) {
            console.log(data.error);
            alert(data.error);
            return;
        }
        $("#dataset-spinner").hide();

        if (data.html === null) {
            $("#centerpanel").hide();
            // disable Split.js
            splitInstance.setSizes([0, 100]);
            // center the right panel
            $("#rightpanel").css("width", "50%");
            $("#rightpanel").css("margin", "auto");

        } else {
            $("#examplearea").html(data.html);
            $("#centerpanel").show();
            // enable Split.js
            splitInstance.setSizes(PanelDivider.load(SPLIT_STORAGE_KEY, DEFAULT_SPLIT_SIZES));
            // reset the right panel width
        }

        showRawData(data);

        total_examples = datasets[dataset].example_count[split];
        current_example_id = data.example_id ?? null;
        showTotalExamples(dataset, total_examples, current_example_id);
        updateOutputViewToggle();
        $("#toggle-names-btn").closest(".page-item").toggle(AnnotatorColumns.canShowNames(data));

        window.generated_outputs = data.generated_outputs;

        createOutputBoxes(data.generated_outputs);
        showSelectedCampaigns();
        updateDisplayedAnnotations();
        highlightSetup();
        exampleLoaded = true;
        refreshMatchView();
        if (focusOnLoad) {
            focusOnLoad = false;
            const index = BrowseFilters.focusIndex(currentMatches());
            if (index >= 0) {
                focusMatch(index);
            }
        }


        window.highlight_ann_campaign = null;
        window.highlight_setup_id = null;
    }).fail(function (response) {
        console.log(response);
        alert("Failed to fetch example.");
    });
}

// The Instructions button: the instructions (or the LLM prompts) of each campaign the viewer may see that annotated this dataset and split.
// With one campaign the button opens its instructions; with several it opens a menu of the campaigns,
// and the dialog shows the instructions of the one picked.
// `browseInstructionsRequest` drops the answer for a dataset or split the viewer has already left.
var browseInstructionsRequest = 0;
var browseInstructionsScope = null;

function instructionsSection(item) {
    const section = $("<section>");
    if (item.html !== undefined) {
        return section.append($("<div>").html(item.html));
    }
    // an LLM campaign: its prompts as the model got them, with the {placeholders} of the example's fields
    for (const prompt of item.prompts) {
        section.append($("<h6>", { class: "mt-3" }).text(prompt.label));
        section.append($("<pre>", { class: "border rounded p-2 bg-light", style: "white-space: pre-wrap;" }).text(prompt.text));
    }
    return section;
}

function loadBrowseInstructions(dataset, split) {
    const request = ++browseInstructionsRequest;
    const button = $("#browse-instructions-button");
    const menu = $("#browse-instructions-menu");
    button.closest(".page-item").hide();
    bootstrap.Modal.getInstance(document.getElementById("browse-instructions-modal"))?.hide();
    bootstrap.Dropdown.getInstance(button[0])?.hide();
    $("#browse-instructions-body").empty();
    menu.empty();
    $.get(`${url_prefix}/browse/instructions`, { dataset: dataset, split: split }, function (data) {
        if (request !== browseInstructionsRequest || !data.success || data.instructions.length === 0) {
            return;
        }
        const items = data.instructions;
        if (items.length === 1) {
            // Bootstrap reads `data-bs-toggle` on each click, so the button opens the dialog straight away
            button.attr("data-bs-toggle", "modal");
            button.off("click.instructions").on("click.instructions", () => showBrowseInstructions(items[0]));
        } else {
            button.attr("data-bs-toggle", "dropdown").off("click.instructions");
            for (const item of items) {
                const link = $("<a>", { class: "dropdown-item", href: "#" }).text(item.campaign_id);
                link.on("click", (event) => {
                    event.preventDefault();
                    showBrowseInstructions(item);
                    bootstrap.Modal.getOrCreateInstance(document.getElementById("browse-instructions-modal")).show();
                });
                menu.append($("<li>").append(link));
            }
        }
        button.closest(".page-item").show();
    });
}

function showBrowseInstructions(item) {
    const what = item.html !== undefined ? "Annotation instructions" : "LLM prompts";
    $("#browse-instructions-title").text(`${what}: ${item.campaign_id}`);
    $("#browse-instructions-body").empty().append(instructionsSection(item));
}

// The page box counts from 1; `current_example_idx`, the URL and the requests count from 0.
function showPageNumber(example_idx) {
    $("#page-input").val(example_idx + 1);
}

// "<number of examples> · <example ID>" next to the example number; the tooltip names the example with the dataset's word
function showTotalExamples(dataset, total, example_id) {
    const label = datasets[dataset].example_label;
    const text = example_id === null ? `${total}` : `${total} \u00b7 ${example_id}`;
    const title = example_id === null ? `Position of the last ${label}` : `Position of the last ${label} \u00b7 ${label} ID`;
    $("#total-examples").text(text).attr("title", title);
}

function unverifiedRenderingNotice(problems) {
    return $('<div>', {
        class: "small text-warning-emphasis mb-1 md-unverified",
        title: "The rendered text failed the offset checks; see the browser console. Use the raw view to be sure.",
    }).text(`Unverified rendering (${problems.length} check problem${problems.length === 1 ? "" : "s"})`);
}

function getAnnotatedOutput(output, annId, annotations) {
    const setup_id = output.setup_id;

    // show the output as stored, so that the text matches the one the spans were made on
    const content = output.output;
    const renderOptions = currentRenderOptions();
    const rendered = renderOptions.format !== "plain";

    var placeholder = rendered
        ? $('<div>', { id: `out-${setup_id}-${annId}-placeholder`, class: `out-placeholder out-${annId}-placeholder md-rendered` })
        : $('<pre>', { id: `out-${setup_id}-${annId}-placeholder`, class: `font-mono out-placeholder out-${annId}-placeholder` });
    var annotated_content;
    var problems = [];

    if (annotations !== null && annotations !== undefined) {
        const annotation_span_categories = annotations.annotation_span_categories;

        // always enable showing overlapping annotations
        const overlapAllowed = true;
        // don't collect reasons when just browsing existing annotations
        const annotateReason = false;
        spanAnnotator.init(annotations.annotation_granularity, overlapAllowed, annotation_span_categories, annotateReason);

        const parId = `out-text-${annId}-par`;

        annotated_content = $(rendered ? '<div>' : '<p>', { id: parId });
        // a campaign whose own config shows citation superscripts split words
        // at citation markers; its spans are drawn on the same atoms
        const splitCitations = SpanRenderers.settings(annotations).citations === "superscript";
        spanAnnotator.addDocument(parId, annotated_content, false, content, { ...renderOptions, splitCitations });
        spanAnnotator.addAnnotations(parId, annotations.annotations);
        problems = spanAnnotator.getDocumentCheck(parId)?.problems || [];
    } else {
        // we do not have outputs for the particular campaign -> grey out the text
        if (annId != "original") {
            placeholder.css("color", "#c2c2c2");
        }
        if (currentDatasetSettings().hasRenderedView) {
            const result = SpanRenderers.renderStatic(content, renderOptions.format, renderOptions);
            annotated_content = result.root;
            problems = result.problems;
            placeholder.data("segments", result.segments);
            if (problems.length > 0) {
                console.warn(`[FactGenie spans] Rendering checks failed for ${setup_id}/${annId} (${renderOptions.format}):`, problems);
            }
        } else {
            // datasets without a rendered view keep the HTML display
            annotated_content = content;
        }
    }
    if (typeof annotated_content === "string") {
        placeholder.html(annotated_content);
    } else {
        placeholder.empty().append(annotated_content);
    }
    placeholder.data("output", output);
    CitationSources.resolve(placeholder[0], { output });
    if (problems.length > 0 && (rendered || renderOptions.citations)) {
        placeholder.prepend(unverifiedRenderingNotice(problems));
    }
    // placeholder.hide();
    return placeholder;
}

function getExampleLevelFields(annotations) {
    if (annotations === null || annotations === undefined) {
        return null;
    }
    // show `outputs.flags`, `outputs.options`, and `outputs.textFields`
    var flags = annotations.flags;
    var options = annotations.options;
    var sliders = annotations.sliders;
    var textFields = annotations.text_fields;

    var html = $('<div>', { class: "p-2 extra-fields" });

    if (annotations.state === "skipped") {
        html.append($('<div>', { class: "small fw-bold" }).text("Skipped"));
        if (annotations.skip_reason) {
            html.append($('<div>', { class: "small mb-1" }).text(annotations.skip_reason));
        }
    }

    if (flags !== undefined && flags.length > 0) {
        var flagsDiv = $('<div>', { class: "small" });
        // flagsDiv.append($('<span class="badge bg-secondary">').html("Flags"));
        for (const flag of flags) {
            var labelDiv = $('<div>', { class: "small text-muted " }).text(`${flag.label}`);
            var valueDiv = $('<div>', { class: "small mb-1 fw-bold" }).text(`${flag.value}`);

            flagsDiv.append(labelDiv);
            flagsDiv.append(valueDiv);
        }
        html.append(flagsDiv);
    }

    if (options !== undefined && options.length > 0) {
        var optionsDiv = $('<div>', { class: "small" });

        for (const option of options) {
            var labelDiv = $('<div>', { class: "small text-muted" }).text(`${option.label}`);
            var valueDiv = $('<div>', { class: "small mb-1 fw-bold" }).text(`${option.value}`);

            optionsDiv.append(labelDiv);
            optionsDiv.append(valueDiv);
        }
        html.append(optionsDiv);
    }

    if (sliders !== undefined && sliders.length > 0) {
        var slidersDiv = $('<div>', { class: "small" });

        for (const slider of sliders) {
            var labelDiv = $('<div>', { class: "small text-muted" }).text(`${slider.label}`);
            var valueDiv = $('<div>', { class: "small mb-1 fw-bold" }).text(`${slider.value}`);

            // one row per slider, so that a filter match can mark it
            slidersDiv.append($('<div>', { class: "browse-slider-row", "data-slider-label": slider.label }).append(labelDiv, valueDiv));
        }
        html.append(slidersDiv);
    }

    if (textFields !== undefined && textFields.length > 0) {
        var textFieldsDiv = $('<div>', { class: "small" });

        for (const textField of textFields) {
            var labelDiv = $('<div>', { class: "small text-muted" }).text(`${textField.label}`);
            var valueDiv = $('<div>', { class: "small mb-1 fw-bold" }).text(`${textField.value}`);

            textFieldsDiv.append(labelDiv);
            textFieldsDiv.append(valueDiv);
        }
        html.append(textFieldsDiv);
    }

    const textLists = textListsBlock(annotations.text_lists, annotations.text_list_empty_labels || {});
    if (textLists) {
        html.append(textLists);
    }
    return html;
}

// Each list with items or a "nothing to add" confirmation: its label, the numbered items with their chosen values
// as badges, or the list's empty label. A list that was not filled shows nothing.
function textListsBlock(textLists, emptyLabels) {
    const lists = (Array.isArray(textLists) ? textLists : []).filter(list => list && typeof list === "object");
    const div = $('<div>', { class: "small browse-text-lists" });
    for (const list of lists) {
        const items = (Array.isArray(list.items) ? list.items : []).filter(item => item && String(item.text ?? "").trim());
        if (!items.length && list.empty_confirmed !== true) {
            continue;
        }
        div.append($('<div>', { class: "small text-muted" }).text(list.label ?? ""));
        if (!items.length) {
            div.append($('<div>', { class: "small mb-1 fw-bold" }).text(emptyLabels[list.label] || "Nothing to add"));
            continue;
        }
        const ol = $('<ol>', { class: "small mb-1 ps-3 browse-text-list-items" });
        items.forEach((item, i) => {
            // list and number (from 1, items with text only) as the filter's list item matches name them
            const li = $('<li>', { class: "fw-bold", "data-list": list.label ?? "", "data-item": i + 1 }).text(item.text);
            for (const choice of Array.isArray(item.choices) ? item.choices : []) {
                for (const value of Array.isArray(choice?.values) ? choice.values : []) {
                    li.append(" ", $('<span>', { class: "badge bg-secondary fw-normal" }).text(`${choice.label}: ${value}`));
                }
            }
            ol.append(li);
        });
        div.append(ol);
    }
    return div.children().length ? div : null;
}

function goToPage(page) {
    dismissNotice();
    current_example_idx = Math.min(page, total_examples - 1);
    current_example_idx = Math.max(0, current_example_idx);

    const dataset = $('#dataset-select').val();
    const split = $('#split-select').val();

    fetchExample(dataset, split, current_example_idx);

    showPageNumber(current_example_idx);
}

function showRawData(data) {
    var rawDataStr = JSON.stringify(data.raw_data, null, 2).replace(/\\n/g, '\n');

    if (rawDataStr[0] == '"') {
        // remove the first and last double quotes
        rawDataStr = rawDataStr.slice(1, -1);
    }
    rawDataStr = rawDataStr.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    $("#rawarea").html(`<pre>${rawDataStr}</pre>`);
}


function showSelectedCampaigns() {
    // keep the columns that were selected on the previous example, so that switching examples does not reset them
    const buttons = $(".btn-ann-select");
    buttons.each(function () {
        setColumnButton($(this), selected_columns.includes($(this).attr("data-ann")));
    });

    // a column named by a permalink is selected too, and its campaign is checked
    if (window.highlight_ann_campaign) {
        showColumnCampaign(window.highlight_ann_campaign);
        buttons.filter(function () {
            return $(this).attr("data-ann") === window.highlight_ann_campaign;
        }).each(function () {
            setColumnButton($(this), true);
        });
    }
    // if no column of the shown campaigns is selected, select the first column of the first one
    const columns = Array.from(current_columns.values());
    const active = $(".btn-ann-select.active").map(function () {
        return $(this).attr("data-ann");
    }).get();
    if (!window.highlight_ann_campaign && AnnotatorColumns.shownColumnIds(columns, active, campaignChoice).length === 0) {
        const first = AnnotatorColumns.defaultColumnId(columns, campaignChoice);
        buttons.filter(function () {
            return $(this).attr("data-ann") === first;
        }).each(function () {
            setColumnButton($(this), true);
        });
    }
}

// Checks the campaign of a column when it is unchecked (a permalink names a column of it).
function showColumnCampaign(column_id) {
    const column = current_columns.get(column_id);
    if (column && !AnnotatorColumns.campaignShown(campaignChoice, column.campaign_id)) {
        campaignChoice = AnnotatorColumns.toggleCampaign(campaignChoice, column.campaign_id, true);
        renderCampaignSelect();
        reloadFilter(currentDataset(), currentSplit());
    }
}

function toggleRaw() {
    // toggle display: none on rawarea and examplearea
    $("#rawarea").toggle();
    $("#examplearea").toggle();
}


function updateDisplayedAnnotations() {
    selected_columns = $(".btn-ann-select.active").map(function () {
        return $(this).attr("data-ann");
    }).get();
    // the columns of unchecked campaigns keep their buttons' state but do not show
    const shown = AnnotatorColumns.shownColumnIds(Array.from(current_columns.values()), selected_columns, campaignChoice);
    AnnotatorColumns.applySelection($("#outputarea"), shown);
    $("#annotations-select .ann-campaign-group").each(function () {
        $(this).toggle(AnnotatorColumns.campaignShown(campaignChoice, $(this).attr("data-campaign")));
    });
    updateCampaignBlocks(shown);

    restoreCollapsedStates();
    updateColumnsHint();
    enableTooltips();
}

$('#page-input').keypress(function (event) {
    // Enter = Go to page
    if (event.keyCode == 13) {
        goToBtn();
    }
});

$("#dataset-select").on("change", changeDataset);
$("#split-select").on("change", changeSplit);

// Handle permalink button clicks
$(document).on('click', '.permalink-btn', function (e) {
    e.stopPropagation(); // Prevent collapsing the card
    e.preventDefault(); // Prevent any default button behavior

    const setup_id = $(this).attr('data-setup-id');
    const ann_id = $(this).attr('data-ann-col');
    const permalink = generatePermalink(setup_id, ann_id);

    // Copy to clipboard
    navigator.clipboard.writeText(permalink).then(function () {
        console.log('Permalink copied to clipboard');
        // Show a brief success indicator
        const btn = e.target.closest('.permalink-btn');
        const originalIcon = btn.innerHTML;
        btn.innerHTML = '<i class="fa fa-check"></i>';
        setTimeout(function () {
            btn.innerHTML = originalIcon;
        }, 1000);
    }).catch(function (err) {
        console.error('Failed to copy permalink to clipboard: ', err);
        // Fallback for older browsers
        const success = fallbackCopyTextToClipboard(permalink);
        if (success) {
            // Show success indicator for fallback method too
            const btn = e.target.closest('.permalink-btn');
            const originalIcon = btn.innerHTML;
            btn.innerHTML = '<i class="fa fa-check"></i>';
            setTimeout(function () {
                btn.innerHTML = originalIcon;
            }, 1000);
        }
    });

    // Update the browser URL
    history.pushState(null, '', permalink);

    // Update window variables for highlighting
    window.highlight_setup_id = setup_id;
    window.highlight_ann_campaign = ann_id !== "original" ? ann_id : null;

    // Ensure the output box is expanded (not collapsed)
    const targetId = `out-${setup_id}-${ann_id === "original" ? ann_id : columnDomId(ann_id)}`;
    const targetElement = document.getElementById(targetId);
    if (targetElement && !targetElement.classList.contains('show')) {
        const bsCollapse = new bootstrap.Collapse(targetElement, {
            toggle: false
        });
        bsCollapse.show();
        // Remove from collapsed_boxes array if present
        collapsed_boxes = collapsed_boxes.filter(id => id !== targetId);
    }

    // Re-highlight the output
    highlightSetup();

    // Scroll to the target output box
    const targetBox = boxesOf(setup_id, ann_id);
    if (targetBox.length > 0) {
        targetBox[0].scrollIntoView({
            behavior: 'smooth',
            block: 'center'
        });
    }
});

$("#badgesSwitch").on("change", function () {
    createOutputBoxes(window.generated_outputs);
    showSelectedCampaigns();
    updateDisplayedAnnotations();
});

$(document).keydown(function (event) {
    const key = event.key;

    if (key === "ArrowRight") {
        event.preventDefault();
        nextBtn();
    } else if (key === "ArrowLeft") {
        event.preventDefault();
        prevBtn();
    }
});

// checking whether the user is navigating to an example using history: if so, we need to load the particular example
window.addEventListener('popstate', function (event) {
    if (window.location.pathname === `/browse`) {
        const params = new URLSearchParams(window.location.search);
        const dataset = params.get('dataset');
        const split = params.get('split');
        const example_idx = params.get('example_idx');
        const setup_id = params.get('setup_id');
        const ann_campaign = params.get('ann_campaign');

        if (dataset && split && example_idx) {
            // Set highlight parameters before loading the example
            window.highlight_setup_id = setup_id;
            window.highlight_ann_campaign = ann_campaign;

            restoreFilterFromUrl(dataset, split).always(() => changeExample(dataset, split, example_idx));
        }
    }
});


$(document).ready(function () {
    // Check for URL parameters on initial load
    const urlParams = new URLSearchParams(window.location.search);
    const setup_id = urlParams.get('setup_id');
    const ann_campaign = urlParams.get('ann_campaign');

    if (setup_id) {
        window.highlight_setup_id = setup_id;
    }
    if (ann_campaign) {
        window.highlight_ann_campaign = ann_campaign;
    }

    const urlFilter = BrowseFilters.parse(window.location.search);
    if (urlFilter) {
        // a shared filter: it is applied first, then the example opens (the first match when the named one is not)
        const e = window.display_example || {
            dataset: $("#dataset-select option:first").val(),
            example_idx: 0,
        };
        e.split = e.split || datasets[e.dataset].splits[0];
        startWithFilter(e, urlFilter);
    }
    else if (window.display_example != null) {
        const e = window.display_example;
        changeExample(e.dataset, e.split, e.example_idx);
    }
    else {
        // select the first dataset from the selectbox
        $("#dataset-select").val(
            $("#dataset-select option:first").val()
        ).trigger("change");
        showPageNumber(current_example_idx);
    }

    enableTooltips();
    initialLoadDone = true;
});

// Restore collapsed states after page change/content load
function restoreCollapsedStates() {
    collapsed_boxes.forEach(targetId => {
        const element = document.getElementById(targetId);
        if (element) {
            const bsCollapse = new bootstrap.Collapse(element, {
                toggle: false
            });
            bsCollapse.hide();
        }
    });
}

// Store collapsed state when boxes are toggled
document.addEventListener('shown.bs.collapse', function (e) {
    const targetId = e.target.id;
    collapsed_boxes = collapsed_boxes.filter(id => id !== targetId);
});

document.addEventListener('hidden.bs.collapse', function (e) {
    const targetId = e.target.id;
    if (!collapsed_boxes.includes(targetId)) {
        collapsed_boxes.push(targetId);
    }
});

// A hint above the outputs when some group of columns is wider than the panel (it then scrolls sideways).
function updateColumnsHint() {
    const overflowing = $("#outputarea .output-group").toArray().some((group) => group.scrollWidth > group.clientWidth + 1);
    $("#columns-hint").toggle(overflowing);
}

if (typeof ResizeObserver !== "undefined" && document.getElementById("outputarea")) {
    new ResizeObserver(updateColumnsHint).observe(document.getElementById("outputarea"));
}

// -----------------
// Filters: the condition builder, the matched examples and the highlights (feature 10)
// -----------------
var browseFilter = null; // ConditionFilter of the builder
var filterSchemaRaw = null; // the schema as the server sent it
var filterSchema = { fields: [] }; // the same with the labels of the names setting
var filterScope = null; // JSON of [dataset, split] the schema and the matches belong to
var filterSchemaRequest = 0;
var appliedFilter = null; // {conditions, mode} of the last Apply, or null
var matchRows = []; // [{split, example_idx, matches}] of the applied filter
var filterPending = false; // the matches are being computed again after a dataset or split change
var exampleLoaded = false;
var focusOnLoad = false; // a link with a filter: the next loaded example focuses its first match (BrowseFilters.focusIndex)

function currentDataset() {
    return $("#dataset-select").val();
}

function currentSplit() {
    return $("#split-select").val();
}

function exampleLabel() {
    return datasets?.[currentDataset()]?.example_label || "example";
}

function filterMode() {
    return BrowseFilters.normalizeMode($("#browse-filter-mode").val());
}

function editedFilter() {
    return { conditions: browseFilter.getConditions(), mode: filterMode() };
}

function setFilterStatus(text, isError = false) {
    $("#browse-filter-status").text(text).toggleClass("text-danger", isError).toggleClass("text-muted", !isError);
}

function updateStaleMarker() {
    $("#browse-filter-stale").toggle(!BrowseFilters.same(editedFilter(), appliedFilter));
}

function browseUrl(dataset, split, example_idx) {
    let url = `${url_prefix}/browse?dataset=${dataset}&split=${split}&example_idx=${example_idx}`;
    const filters = appliedFilter && BrowseFilters.serialize(appliedFilter.conditions, appliedFilter.mode);
    return filters ? `${url}&filters=${encodeURIComponent(filters)}` : url;
}

// The filter is part of the URL of the example that is open.
function updateUrl() {
    if (exampleLoaded) {
        history.replaceState(null, "", browseUrl(currentDataset(), currentSplit(), current_example_idx));
    }
}

// Sets the schema of the builder with the annotator labels of the names setting; returns the conditions it dropped.
function applySchemaLabels() {
    const before = filterSchema;
    filterSchema = BrowseFilters.withAnnotatorLabels(filterSchemaRaw, (option) => AnnotatorColumns.text(option));
    const dropped = browseFilter.setSchema(filterSchema);
    return dropped.map((c) => before.fields.find((f) => f.name === c.field)?.label || c.field);
}

// The schema of the chosen campaigns. Asked for all campaigns, it also gives the campaigns to choose from.
function loadFilterSchema(dataset, split) {
    const request = ++filterSchemaRequest;
    const campaigns = AnnotatorColumns.campaignsParam(campaignChoice);
    const params = { dataset: dataset, split: split };
    if (campaigns) {
        params.campaign = campaigns;
    }
    return $.ajax({ url: `${url_prefix}/browse/query/schema`, data: params, traditional: true })
        .done((data) => {
            if (request !== filterSchemaRequest || !data.success) {
                return;
            }
            if (!campaigns) {
                campaignChoice = AnnotatorColumns.campaignChoice(data.campaigns);
                renderCampaignSelect();
            }
            filterSchemaRaw = data.schema;
            const dropped = applySchemaLabels();
            setFilterStatus(dropped.length ? `Removed conditions with no data here: ${dropped.join(", ")}` : "");
            updateStaleMarker();
        })
        .fail(() => setFilterStatus("The filter fields could not be loaded.", true));
}

function runFilter(dataset, split, filter) {
    // typed text on the annotator searches the names on screen
    const body = { dataset: dataset, splits: [split], conditions: filter.conditions, mode: filter.mode, show_names: AnnotatorColumns.showNames() };
    const campaigns = AnnotatorColumns.campaignsParam(campaignChoice);
    if (campaigns) {
        body.campaigns = campaigns;
    }
    return $.ajax({
        url: `${url_prefix}/browse/query/filter`,
        method: "POST",
        contentType: "application/json",
        data: JSON.stringify(body),
    });
}

function filterError(xhr) {
    return xhr?.responseJSON?.error || "The filter could not be applied.";
}

function storeApplied(filter, rows) {
    appliedFilter = filter;
    matchRows = rows;
    filterPending = false;
}

function matchedIndices() {
    return BrowseFilters.indices(matchRows, currentSplit());
}

function currentMatches() {
    const row = matchRows.find((r) => String(r.split) === String(currentSplit()) && Number(r.example_idx) === Number(current_example_idx));
    return row ? row.matches : [];
}

// Count text, match list and highlights of the open example.
function refreshMatchView() {
    let text = "";
    if (filterPending) {
        text = "Filtering...";
    } else if (appliedFilter) {
        const indices = matchedIndices();
        text = BrowseFilters.countText(BrowseFilters.position(indices, Number(current_example_idx)), indices.length, exampleLabel());
    }
    $("#browse-filter-count").text(text);
    renderMatchList();
    drawHighlights(-1);
}

function applyFilters() {
    const filter = editedFilter();
    if (!filter.conditions.length) {
        resetFilters();
        return;
    }
    const dataset = currentDataset();
    const split = currentSplit();
    const scope = JSON.stringify([dataset, split]);
    runFilter(dataset, split, filter)
        .done((data) => {
            if (!data.success || scope !== filterScope) {
                return;
            }
            storeApplied(filter, data.rows);
            setFilterStatus("");
            updateUrl();
            updateStaleMarker();
            const indices = matchedIndices();
            if (indices.length && !indices.includes(Number(current_example_idx))) {
                goToPage(indices[0]);
            } else {
                refreshMatchView();
            }
        })
        .fail((xhr) => setFilterStatus(filterError(xhr), true));
}

function resetFilters() {
    browseFilter.clear();
    $("#browse-filter-mode").val("all");
    appliedFilter = null;
    matchRows = [];
    filterPending = false;
    setFilterStatus("");
    updateUrl();
    updateStaleMarker();
    refreshMatchView();
}

// A dataset or split the filter was not built for: all its campaigns are chosen, new fields, and the applied filter
// is run again on them.
function onFilterScopeChange(dataset, split) {
    campaignChoice = AnnotatorColumns.campaignChoice([]);
    renderCampaignSelect();
    reloadFilter(dataset, split);
}

// New fields for the dataset, split and chosen campaigns; the applied filter is run again on them.
var filterReload = 0;
function reloadFilter(dataset, split) {
    const hadFilter = appliedFilter !== null;
    const scope = filterScope;
    const reload = ++filterReload;
    const current = () => scope === filterScope && reload === filterReload;
    matchRows = [];
    filterPending = hadFilter;
    if (hadFilter) {
        refreshMatchView();
    }
    loadFilterSchema(dataset, split).always(() => {
        if (!hadFilter || !current()) {
            return;
        }
        const filter = editedFilter();
        if (!filter.conditions.length) {
            appliedFilter = null;
            filterPending = false;
            updateUrl();
            updateStaleMarker();
            refreshMatchView();
            return;
        }
        runFilter(dataset, split, filter)
            .done((data) => {
                if (current() && data.success) {
                    storeApplied(filter, data.rows);
                    updateUrl();
                    updateStaleMarker();
                    refreshMatchView();
                }
            })
            .fail((xhr) => {
                if (!current()) {
                    return;
                }
                filterPending = false;
                setFilterStatus(filterError(xhr), true);
                refreshMatchView();
            });
    });
}

function ensureFilterScope(dataset, split) {
    const scope = JSON.stringify([dataset, split]);
    if (scope !== filterScope) {
        filterScope = scope;
        onFilterScopeChange(dataset, split);
    }
}

// Navigation moves through the matched examples while a filter is applied.
function stepMatched(direction) {
    const target = BrowseFilters.neighbour(matchedIndices(), Number(current_example_idx), direction);
    if (target !== null) {
        goToPage(target);
    }
}

function startBtn() {
    const indices = matchedIndices();
    if (!appliedFilter) {
        goToPage(0);
    } else if (indices.length) {
        goToPage(indices[0]);
    }
}

function endBtn() {
    const indices = matchedIndices();
    if (!appliedFilter) {
        goToPage(total_examples - 1);
    } else if (indices.length) {
        goToPage(indices[indices.length - 1]);
    }
}

function prevBtn() {
    appliedFilter ? stepMatched(-1) : goToPage(current_example_idx - 1);
}

function nextBtn() {
    appliedFilter ? stepMatched(1) : goToPage(current_example_idx + 1);
}

function randomBtn() {
    const indices = matchedIndices();
    if (!appliedFilter) {
        goToPage(randInt(total_examples - 1));
    } else if (indices.length) {
        goToPage(indices[randInt(indices.length)]);
    }
}

// The names toggle: the same condition keys with the other labels (nothing is dropped). An applied filter with typed
// text on the annotator runs again, as that text searches the names on screen.
function relabelFilter() {
    if (filterSchemaRaw) {
        applySchemaLabels();
        updateStaleMarker();
    }
    renderMatchList();
    const typedAnnotator = (appliedFilter?.conditions || []).some((c) => c.field === "annotator" && !["eq", "neq"].includes(c.op));
    if (typedAnnotator) {
        rerunApplied();
    }
}

function rerunApplied() {
    const filter = appliedFilter;
    const dataset = currentDataset();
    const split = currentSplit();
    const scope = filterScope;
    filterPending = true;
    refreshMatchView();
    runFilter(dataset, split, filter)
        .done((data) => {
            if (data.success && scope === filterScope && appliedFilter === filter) {
                storeApplied(filter, data.rows);
                refreshMatchView();
            }
        })
        .fail((xhr) => {
            if (appliedFilter === filter) {
                filterPending = false;
                setFilterStatus(filterError(xhr), true);
                refreshMatchView();
            }
        });
}

// The match list: one row per match of the open example.
function renderMatchList() {
    const details = currentMatches();
    const list = $("#browse-match-list").empty();
    if (!appliedFilter || details.length === 0) {
        list.hide();
        return;
    }
    const group = $("<div>", { class: "list-group browse-match-rows" });
    details.forEach((detail, i) => {
        const text = MatchHighlights.label(detail, filterSchema, { annotatorLabel: (annotator) => AnnotatorColumns.text(annotator) });
        const row = $("<button>", { type: "button", class: "list-group-item list-group-item-action py-1 small browse-match-row" })
            .attr("data-match", i)
            .text(`${i + 1}. ${text}`);
        row.on("click", () => focusMatch(i));
        group.append(row);
    });
    list.append(group).show();
}

function cardsOf(setup_id, column_id = null) {
    return $(".output-box").filter(function () {
        return $(this).attr("data-setup-id") === setup_id && (column_id === null || $(this).attr("data-ann-col") === column_id);
    });
}

// The name of an annotator in the note of a setup line ("skipped: …").
function setupNoteNames(setup_id, column_id) {
    return $("#outputarea .setup-line").filter(function () {
        return $(this).attr("data-setup-id") === setup_id;
    }).find(".setup-note-name").filter(function () {
        return $(this).attr("data-ann-col") === column_id;
    });
}

function outputText(setup_id) {
    return (window.generated_outputs || []).find((o) => o.setup_id === setup_id)?.output ?? "";
}

// Marks one match in an output card: through the pieces of the card's text when it has them (rendered text or
// span atoms), else by searching its text nodes.
function markInCard(card, match, rawText) {
    let source = null;
    const segments = card.find(".out-placeholder").data("segments");
    if (segments) {
        source = { rawText: rawText, pieces: MatchHighlights.piecesFromSegments(segments) };
    } else {
        const pieces = MatchHighlights.piecesFromAtoms(card[0]);
        if (pieces.length) {
            source = { rawText: rawText, pieces: pieces };
        }
    }
    MatchHighlights.mark(card[0], [match], source);
}

function markDetail(detail, focus) {
    const text = detail.matched_text || "";
    const word = detail.op === "word";
    const columns = Array.from(current_columns.values());
    const setup_id = detail.setup_id;
    if (detail.target === "input" || detail.target === "part") {
        if (text) {
            MatchHighlights.mark(document.getElementById("examplearea"), [{ text: text, kind: "text", word: word, focus: focus }]);
        }
    } else if (detail.target === "output") {
        if (text) {
            // the focus goes to the first card that is shown (cards of hidden annotator columns are in the page too)
            const cards = cardsOf(setup_id);
            const shown = cards.filter(":visible");
            const focusCard = (shown.length ? shown : cards)[0];
            cards.each(function () {
                markInCard($(this), { text: text, kind: "text", word: word, focus: focus && this === focusCard }, outputText(setup_id));
            });
        }
    } else if (detail.target === "span") {
        const column = BrowseFilters.columnForDetail(detail, columns);
        const spanText = detail.span_text || text;
        if (column && spanText) {
            const match = { text: spanText, kind: "span", start: detail.start, focus: focus };
            cardsOf(setup_id, column).each(function () {
                markInCard($(this), match, outputText(setup_id));
            });
        }
    } else if (detail.target === "list_item") {
        const column = BrowseFilters.columnForDetail(detail, columns);
        cardsOf(setup_id, column).find(".browse-text-list-items li").filter(function () {
            return $(this).attr("data-list") === String(detail.list ?? "") && Number($(this).attr("data-item")) === Number(detail.item);
        }).each(function () {
            MatchHighlights.mark(this, [text ? { text: text, kind: "text", word: word, focus: focus } : { kind: "box", focus: focus }]);
        });
    } else if (detail.target === "slider") {
        const column = BrowseFilters.columnForDetail(detail, columns);
        cardsOf(setup_id, column).find(".browse-slider-row").filter(function () {
            return $(this).attr("data-slider-label") === detail.slider_label;
        }).each(function () {
            MatchHighlights.mark(this, [{ kind: "slider", focus: focus }]);
        });
    } else if (detail.target === "annotation") {
        const column = BrowseFilters.columnForDetail(detail, columns);
        const cards = cardsOf(setup_id, column);
        // a skipped record has no box: its annotator's name on the setup line is marked instead
        const targets = cards.is('[data-empty="skipped"]') ? setupNoteNames(setup_id, column) : cards;
        targets.each(function () {
            MatchHighlights.mark(this, [{ kind: "box", focus: focus }]);
        });
    } else if (detail.target === "setup" && setup_id) {
        cardsOf(setup_id, "original").each(function () {
            MatchHighlights.mark(this, [{ kind: "box", focus: focus }]);
        });
    }
}

// Draws the matches of the open example (the one at `focusIndex`, if any, as the focus) and clears the old marks.
// A whole card is outlined (an annotator's record, a setup) only when nothing narrower matched, or as the focus.
function drawHighlights(focusIndex) {
    MatchHighlights.clear(document.getElementById("examplearea"));
    MatchHighlights.clear(document.getElementById("outputarea"));
    if (!appliedFilter || !exampleLoaded) {
        return;
    }
    const matches = currentMatches();
    const narrower = matches.some((d) => !BrowseFilters.isBoxMatch(d));
    matches.forEach((detail, i) => {
        if (i === focusIndex || !narrower || !BrowseFilters.isBoxMatch(detail)) {
            markDetail(detail, i === focusIndex);
        }
    });
}

// A click on a match: shows the annotator's column, expands the card, marks the match as the focus and scrolls to it.
function focusMatch(index) {
    const detail = currentMatches()[index];
    if (!detail) {
        return;
    }
    const columnId = BrowseFilters.columnForDetail(detail, Array.from(current_columns.values()));
    if (columnId !== null) {
        const button = $(".btn-ann-select").filter(function () {
            return $(this).attr("data-ann") === columnId;
        });
        if (button.length && !button.hasClass("active")) {
            setColumnButton(button, true);
            updateDisplayedAnnotations();
        }
    }
    drawHighlights(index);
    $(".browse-match-row").removeClass("active").filter(function () {
        return Number($(this).attr("data-match")) === index;
    }).addClass("active");

    const target = document.querySelector("#examplearea .match-focus, #outputarea .match-focus");
    if (!target) {
        return;
    }
    const scroll = () => target.scrollIntoView({ behavior: "smooth", block: "center" });
    const row = $(target).closest(".output-group");
    if (row.hasClass("setup-collapsed")) {
        setSetupCollapsed(row.attr("data-setup-id"), false);
    }
    const body = $(target).closest(".output-box").find(".card-body")[0];
    if (body && !body.classList.contains("show")) {
        // a collapsed card has no height yet: scroll once it is open
        body.addEventListener("shown.bs.collapse", scroll, { once: true });
        new bootstrap.Collapse(body, { toggle: false }).show();
        collapsed_boxes = collapsed_boxes.filter((id) => id !== body.id);
    } else {
        scroll();
    }
}

// Page load with `filters` in the URL: the filter is applied first, then the example is opened (the one named by
// `example_idx` when it is a match, else the first match).
function startWithFilter(start, urlFilter) {
    const { dataset, split } = start;
    $("#dataset-select").val(dataset);
    $("#split-select").empty();
    for (const s of datasets[dataset].splits) {
        $("#split-select").append(`<option value="${s}">${s}</option>`);
    }
    $("#split-select").val(split);
    filterScope = JSON.stringify([dataset, split]);
    const open = (example_idx) => changeExample(dataset, split, example_idx);

    loadFilterSchema(dataset, split).always(() => {
        browseFilter.setConditions(urlFilter.conditions);
        $("#browse-filter-mode").val(urlFilter.mode);
        const filter = editedFilter();
        if (filter.conditions.length < urlFilter.conditions.length) {
            setFilterStatus("Some conditions were ignored: this dataset has no such fields.");
        }
        if (!filter.conditions.length) {
            open(start.example_idx);
            updateStaleMarker();
            return;
        }
        runFilter(dataset, split, filter)
            .done((data) => {
                if (!data.success) {
                    open(start.example_idx);
                    return;
                }
                storeApplied(filter, data.rows);
                focusOnLoad = true;
                const picked = BrowseFilters.pickExample(data.rows.filter((r) => String(r.split) === String(split)), start.example_idx);
                open(picked ?? start.example_idx);
            })
            .fail((xhr) => {
                setFilterStatus(filterError(xhr), true);
                open(start.example_idx);
            });
    });
}

// The back and forward buttons: the filter of the URL becomes the applied one before its example opens.
function restoreFilterFromUrl(dataset, split) {
    const urlFilter = BrowseFilters.parse(window.location.search);
    if (BrowseFilters.same(urlFilter, appliedFilter)) {
        return $.Deferred().resolve().promise();
    }
    if (!urlFilter) {
        browseFilter.clear();
        $("#browse-filter-mode").val("all");
        appliedFilter = null;
        matchRows = [];
        updateStaleMarker();
        return $.Deferred().resolve().promise();
    }
    browseFilter.setConditions(urlFilter.conditions);
    $("#browse-filter-mode").val(urlFilter.mode);
    return runFilter(dataset, split, urlFilter).done((data) => {
        if (data.success) {
            storeApplied(urlFilter, data.rows);
            updateStaleMarker();
        }
    });
}

$("#browse-apply-filters").on("click", applyFilters);
$("#browse-reset-filters").on("click", resetFilters);
$("#browse-filter-mode").on("change", updateStaleMarker);
browseFilter = ConditionFilter.create(document.getElementById("browse-filter-conditions"), {
    schema: filterSchema,
    onChange: updateStaleMarker,
});
