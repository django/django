"use strict";
{
    const getOptionGroupName = (option) => option.parentElement.label;
    const SelectBox = {
        cache: {},
        init: function (id) {
            const box = document.getElementById(id);
            SelectBox.cache[id] = [];
            const cache = SelectBox.cache[id];
            for (const [index, node] of Array.from(box.options).entries()) {
                const group = getOptionGroupName(node);
                cache.push({
                    group,
                    value: node.value,
                    text: node.text,
                    displayed: 1,
                    order: index,
                });
            }
            // Ungrouped options are already in their original order.
            if (cache.some((item) => item.group)) {
                SelectBox.sort(id);
            }
        },
        redisplay: function (id) {
            // Repopulate HTML select box from cache
            const box = document.getElementById(id);
            const scroll_value_from_top = box.scrollTop;
            box.innerHTML = "";
            let node = box;
            let currentOptgroup = null;
            for (const option of SelectBox.cache[id]) {
                if (option.displayed) {
                    // Create a new optgroup when the group changes
                    if (option.group && option.group !== currentOptgroup) {
                        currentOptgroup = option.group;
                        node = document.createElement("optgroup");
                        node.setAttribute("label", option.group);
                        box.appendChild(node);
                    } else if (!option.group && currentOptgroup !== null) {
                        // Back to ungrouped options
                        currentOptgroup = null;
                        node = box;
                    }
                    const new_option = new Option(
                        option.text,
                        option.value,
                        false,
                        false,
                    );
                    // Shows a tooltip when hovering over the option
                    new_option.title = option.text;
                    node.appendChild(new_option);
                }
            }
            box.scrollTop = scroll_value_from_top;
        },
        filter: function (id, text) {
            // Redisplay the HTML select box, displaying only the choices containing ALL
            // the words in text. (It's an AND search.)
            const tokens = text.toLowerCase().split(/\s+/);
            for (const node of SelectBox.cache[id]) {
                node.displayed = 1;
                const node_text = node.text.toLowerCase();
                for (const token of tokens) {
                    if (!node_text.includes(token)) {
                        node.displayed = 0;
                        break; // Once the first token isn't found we're done
                    }
                }
            }
            SelectBox.redisplay(id);
        },
        get_hidden_node_count(id) {
            const cache = SelectBox.cache[id] || [];
            return cache.filter((node) => node.displayed === 0).length;
        },
        delete_from_cache: function (id, value) {
            const cache = SelectBox.cache[id];
            const index = cache.findIndex((item) => item.value === value);
            if (index !== -1) {
                return cache.splice(index, 1)[0];
            }
        },
        add_to_cache: function (id, option) {
            SelectBox.cache[id].push({
                group: option.group,
                value: option.value,
                text: option.text,
                displayed: 1,
                // Options added via the related object popup go last.
                order: option.order ?? Number.MAX_SAFE_INTEGER,
            });
        },
        move: function (from, to, moveAll = false) {
            const from_box = document.getElementById(from);
            for (const option of from_box.options) {
                if (!moveAll && !option.selected) {
                    continue;
                }
                const cached = SelectBox.delete_from_cache(from, option.value);
                if (cached) {
                    SelectBox.add_to_cache(to, {
                        group: getOptionGroupName(option),
                        value: option.value,
                        text: option.text,
                        order: cached.order,
                    });
                }
            }
            // Keep grouped options alphabetical and ungrouped options in their original order.
            if (SelectBox.cache[to].some((item) => item.group)) {
                SelectBox.sort(to);
            } else {
                SelectBox.cache[to].sort((a, b) => a.order - b.order);
            }
            SelectBox.redisplay(from);
            SelectBox.redisplay(to);
        },
        move_all: function (from, to) {
            SelectBox.move(from, to, true);
        },
        sort: function (id) {
            SelectBox.cache[id].sort(function (a, b) {
                a =
                    ((a.group && a.group.toLowerCase()) || "") +
                    a.text.toLowerCase();
                b =
                    ((b.group && b.group.toLowerCase()) || "") +
                    b.text.toLowerCase();
                if (a > b) {
                    return 1;
                }
                if (a < b) {
                    return -1;
                }
                return 0;
            });
        },
        select_all: function (id) {
            const box = document.getElementById(id);
            for (const option of box.options) {
                option.selected = true;
            }
        },
    };
    window.SelectBox = SelectBox;
}
