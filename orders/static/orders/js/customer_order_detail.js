
document.addEventListener("DOMContentLoaded", function () {
    "use strict";

    const walletLinks = document.querySelectorAll(
        ".customer-order-wallet-link"
    );

    walletLinks.forEach(function (link) {
        link.addEventListener("click", function () {
            link.classList.add("wallet-link-loading");
        });
    });
});
