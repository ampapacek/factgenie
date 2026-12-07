// The browser backup of a batch the annotator is working on (batch-save mode): what is stored, under which key,
// and how it is put back after a reload. annotate.js does the page work with it.

const annotationBackup = {
    // The fields an annotator fills in; everything else of an item comes from the server.
    FIELDS: ["annotations", "flags", "options", "sliders", "textFields", "textLists", "skipped", "skipReason",
        "timeLastAccessed", "timeLastSaved"],

    // One backup per campaign and annotator.
    key(campaignId, annotatorId) {
        return `factgenie_annotation_backup:${campaignId}:${annotatorId}`;
    },

    // Which examples a batch holds, in order; a backup is restored only into the same batch.
    signature(items) {
        return items.map((item) => [item.dataset, item.split, item.setup_id, item.example_idx].join("|"));
    },

    build(campaignId, annotatorId, items, completed, currentIdx) {
        const fields = items.map((item) => {
            const copy = {};
            for (const name of annotationBackup.FIELDS) {
                if (item[name] !== undefined) {
                    copy[name] = item[name];
                }
            }
            return copy;
        });
        return {
            timestamp: new Date().toISOString(),
            campaign_id: campaignId,
            annotator_id: annotatorId,
            signature: annotationBackup.signature(items),
            fields: fields,
            completed: completed,
            current_idx: currentIdx,
        };
    },

    // Put the stored work into `items`. Returns {completed, current_idx} or null when the backup is missing,
    // unreadable or belongs to another campaign, annotator or batch (then `items` stay untouched).
    restore(backup, campaignId, annotatorId, items) {
        if (!backup || backup.campaign_id !== campaignId || backup.annotator_id !== annotatorId) {
            return null;
        }
        const signature = annotationBackup.signature(items);
        if (!Array.isArray(backup.signature) || JSON.stringify(backup.signature) !== JSON.stringify(signature)) {
            return null;
        }
        if (!Array.isArray(backup.fields) || backup.fields.length !== items.length) {
            return null;
        }
        backup.fields.forEach((fields, i) => {
            for (const name of annotationBackup.FIELDS) {
                if (fields[name] !== undefined) {
                    items[i][name] = fields[name];
                }
            }
        });
        const completed = (Array.isArray(backup.completed) ? backup.completed : []).filter(
            (i) => Number.isInteger(i) && i >= 0 && i < items.length
        );
        const current = Number.isInteger(backup.current_idx) && backup.current_idx >= 0 && backup.current_idx < items.length
            ? backup.current_idx : 0;
        return { completed: completed, current_idx: current };
    },

    // The stored backup, or null when there is none or it cannot be read.
    read(storage, key) {
        try {
            const raw = storage.getItem(key);
            return raw ? JSON.parse(raw) : null;
        } catch (error) {
            return null;
        }
    },
};

if (typeof module !== "undefined") {
    module.exports = annotationBackup;
}
