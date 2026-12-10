"use strict";
{
    const getOptionGroupName = (option) => option.parentElement.label;
    const SelectBox = {
        cache: {},
        init: function (id) {
            const box = document.getElementById(id);
            SelectBox.cache[id] = [];
            const cache = SelectBox.cache[id];
            for (const node of box.options) {
                const group = getOptionGroupName(node);
                cache.push({
                    group,
                    value: node.value,
                    text: node.text,
                    displayed: 1,
                });
            }
            // Only sort if there are any groups (to preserve existing behavior for non-grouped selects)
            if (cache.some((item) => item.group)) {
                SelectBox.sort(id);
            }
            SelectBox.init_list(id);
        },
        // The <select multiple> element is kept as the source of truth for
        // selection state and form submission, but its native option list
        // isn't rendered reliably across browsers/devices (e.g. iOS/iPadOS
        // WebKit replaces it with a compact summary control that hides the
        // choices). A plain, always-visible list of the same options is
        // rendered alongside it instead, and kept in sync on every redisplay.
        init_list: function (id) {
            const box = document.getElementById(id);
            box.tabIndex = -1;
            const list = document.createElement("ul");
            list.id = id + "_list";
            list.className = "selector-list";
            list.dataset.selectId = id;
            list.setAttribute("role", "listbox");
            list.setAttribute("aria-multiselectable", "true");
            const labelledby = box.getAttribute("aria-labelledby");
            if (labelledby) {
                list.setAttribute("aria-labelledby", labelledby);
            }
            box.insertAdjacentElement("afterend", list);
            list.addEventListener("click", function (e) {
                const li = e.target.closest(".selector-list-option");
                if (!li) {
                    return;
                }
                const option = Array.from(box.options).find(
                    (opt) => opt.value === li.dataset.value,
                );
                if (!option) {
                    return;
                }
                option.selected = !option.selected;
                li.classList.toggle("selected", option.selected);
                li.setAttribute(
                    "aria-selected",
                    option.selected ? "true" : "false",
                );
                box.dispatchEvent(new Event("change", { bubbles: true }));
            });
            list.addEventListener("keydown", function (e) {
                if (e.key !== "Enter" && e.key !== " ") {
                    return;
                }
                const li = e.target.closest(".selector-list-option");
                if (!li) {
                    return;
                }
                e.preventDefault();
                li.click();
            });
            SelectBox.redisplay_list(id);
        },
        redisplay_list: function (id) {
            const list = document.getElementById(id + "_list");
            if (!list) {
                return;
            }
            const box = document.getElementById(id);
            list.innerHTML = "";
            for (const node of box.querySelectorAll("option, optgroup")) {
                const li = document.createElement("li");
                if (node.tagName === "OPTGROUP") {
                    li.className = "selector-list-optgroup";
                    li.textContent = node.label;
                    li.setAttribute("role", "presentation");
                } else {
                    li.className = "selector-list-option";
                    li.textContent = node.text;
                    li.title = node.text;
                    li.dataset.value = node.value;
                    li.tabIndex = 0;
                    li.setAttribute("role", "option");
                    li.setAttribute(
                        "aria-selected",
                        node.selected ? "true" : "false",
                    );
                    if (node.selected) {
                        li.classList.add("selected");
                    }
                }
                list.appendChild(li);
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
            SelectBox.redisplay_list(id);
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
            let delete_index = null;
            const cache = SelectBox.cache[id];
            for (const [i, node] of cache.entries()) {
                if (node.value === value) {
                    delete_index = i;
                    break;
                }
            }
            cache.splice(delete_index, 1);
        },
        add_to_cache: function (id, option) {
            SelectBox.cache[id].push({
                group: option.group,
                value: option.value,
                text: option.text,
                displayed: 1,
            });
        },
        cache_contains: function (id, value) {
            // Check if an item is contained in the cache
            for (const node of SelectBox.cache[id]) {
                if (node.value === value) {
                    return true;
                }
            }
            return false;
        },
        move: function (from, to) {
            const from_box = document.getElementById(from);
            for (const option of from_box.options) {
                const option_value = option.value;
                if (
                    option.selected &&
                    SelectBox.cache_contains(from, option_value)
                ) {
                    const group = getOptionGroupName(option);
                    SelectBox.add_to_cache(to, {
                        group,
                        value: option_value,
                        text: option.text,
                        displayed: 1,
                    });
                    SelectBox.delete_from_cache(from, option_value);
                }
            }
            // Only sort if there are any groups (to preserve existing behavior for non-grouped selects)
            if (SelectBox.cache[to].some((item) => item.group)) {
                SelectBox.sort(to);
            }
            SelectBox.redisplay(from);
            SelectBox.redisplay(to);
        },
        move_all: function (from, to) {
            const from_box = document.getElementById(from);
            for (const option of from_box.options) {
                const option_value = option.value;
                if (SelectBox.cache_contains(from, option_value)) {
                    const group = getOptionGroupName(option);
                    SelectBox.add_to_cache(to, {
                        group,
                        value: option_value,
                        text: option.text,
                        displayed: 1,
                    });
                    SelectBox.delete_from_cache(from, option_value);
                }
            }
            // Only sort if there are any groups (to preserve existing behavior for non-grouped selects)
            if (SelectBox.cache[to].some((item) => item.group)) {
                SelectBox.sort(to);
            }
            SelectBox.redisplay(from);
            SelectBox.redisplay(to);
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
