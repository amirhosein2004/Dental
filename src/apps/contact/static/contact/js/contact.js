(function () {
    'use strict';

    function initAddressCopy() {
        document.querySelectorAll('[data-copy-address]').forEach(button => {
            if (!navigator.clipboard) return;
            const label = button.querySelector('span');
            button.hidden = false;
            button.addEventListener('click', async () => {
                try {
                    await navigator.clipboard.writeText(button.dataset.copyAddress);
                    label.textContent = 'کپی شد';
                } catch {
                    label.textContent = 'کپی نشد';
                }
                setTimeout(() => { label.textContent = 'کپی آدرس'; }, 2000);
            });
        });
    }

    function initForm() {
        const form = document.querySelector('.needs-validation');
        if (!form) return;

        form.addEventListener('submit', function (event) {
            if (!form.checkValidity()) {
                event.preventDefault();
                event.stopPropagation();
                form.classList.add('was-validated');
            }
        }, false);

        form.querySelectorAll('.form-control').forEach(function (input) {
            input.addEventListener('blur', function () {
                if (!input.checkValidity() && !input.classList.contains('shake')) {
                    input.classList.add('shake');
                    setTimeout(function () { input.classList.remove('shake'); }, 300);
                }
            });
        });
    }

    function init() {
        initForm();
        initAddressCopy();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
