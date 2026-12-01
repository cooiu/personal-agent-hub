'use strict';

for (const button of document.querySelectorAll('[data-copy]')) {
    button.addEventListener('click', async () => {
        const target = document.getElementById(button.dataset.copy);
        if (!target) return;
        const label = button.textContent;
        try {
            await navigator.clipboard.writeText(target.textContent);
            button.textContent = '已复制';
        } catch {
            const range = document.createRange();
            range.selectNodeContents(target);
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
            button.textContent = '已选中文字';
        }
        window.setTimeout(() => { button.textContent = label; }, 1600);
    });
}
