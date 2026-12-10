document.addEventListener("DOMContentLoaded", function () {

    const container = document.getElementById(
        "referralRewardContainer"
    );

    if (!container) return;

    const checkUrl = container.dataset.checkUrl;
    const dismissUrl = container.dataset.dismissUrl;
    const walletUrl = container.dataset.walletUrl;

    const csrfInput = document.querySelector(
        "#referralCsrfForm input[name='csrfmiddlewaretoken']"
    );

    if (!csrfInput) return;

    const csrfToken = csrfInput.value;

    let popupOpen = false;
    let currentNotificationId = null;

    function createPopup(notification) {

        if (popupOpen) return;

        popupOpen = true;
        currentNotificationId = notification.id;

        const overlay = document.createElement("div");
        overlay.className = "referral-reward-overlay";

        overlay.setAttribute("role", "dialog");
        overlay.setAttribute("aria-modal", "true");
        overlay.setAttribute(
            "aria-labelledby",
            "referral-reward-title"
        );

        const modal = document.createElement("div");
        modal.className = "referral-reward-modal";

        const form = document.createElement("div");

        const closeButton = document.createElement("button");
        closeButton.type = "button";
        closeButton.className = "referral-reward-close";
        closeButton.setAttribute("aria-label", "Close notification");
        closeButton.innerHTML = "&times;";

        const icon = document.createElement("div");
        icon.className = "referral-reward-icon";
        icon.innerHTML = '<i class="fa-solid fa-wallet"></i>';

        const label = document.createElement("div");
        label.className = "referral-reward-label";
        label.textContent = "REFERRAL REWARD";

        const title = document.createElement("h2");
        title.id = "referral-reward-title";
        title.textContent = "Referral Reward Credited!";

        const amount = document.createElement("div");
        amount.className = "referral-reward-amount";
        amount.textContent = "+₹" + notification.amount;

        const message = document.createElement("p");
        message.textContent =
            "Your referral reward has been successfully credited to your Shristi Wallet.";

        const walletButton = document.createElement("button");
        walletButton.type = "button";
        walletButton.className = "referral-reward-wallet-button";
        walletButton.textContent = "Go to Wallet";

        form.append(
            closeButton,
            icon,
            label,
            title,
            amount,
            message,
            walletButton
        );

        modal.appendChild(form);
        overlay.appendChild(modal);
        container.appendChild(overlay);

        closeButton.addEventListener("click", function () {
            dismissNotification("close");
        });

        walletButton.addEventListener("click", function () {
            dismissNotification("wallet");
        });
    }

    async function dismissNotification(action) {

        if (!currentNotificationId) return;

        const formData = new FormData();

        formData.append(
            "notification_id",
            currentNotificationId
        );

        formData.append("action", action);

        try {

            const response = await fetch(dismissUrl, {
                method: "POST",
                headers: {
                    "X-CSRFToken": csrfToken,
                    "X-Requested-With": "XMLHttpRequest"
                },
                body: formData,
                credentials: "same-origin"
            });

            if (!response.ok) {
                throw new Error("Unable to dismiss notification.");
            }

            const data = await response.json();

            if (!data.success) {
                throw new Error("Notification dismissal failed.");
            }

            const overlay = container.querySelector(
                ".referral-reward-overlay"
            );

            if (overlay) {
                overlay.remove();
            }

            popupOpen = false;
            currentNotificationId = null;

            if (action === "wallet") {
                window.location.href = data.redirect_url || walletUrl;
            }

        } catch (error) {
            console.error(
                "Referral notification error:",
                error
            );
        }
    }

    async function checkNotifications() {

        if (popupOpen) return;

        try {

            const response = await fetch(checkUrl, {
                method: "GET",
                headers: {
                    "X-Requested-With": "XMLHttpRequest"
                },
                credentials: "same-origin",
                cache: "no-store"
            });

            if (!response.ok) return;

            const data = await response.json();

            if (
                data.success &&
                data.notification &&
                !popupOpen
            ) {
                createPopup(data.notification);
            }

        } catch (error) {

            console.error(
                "Unable to check referral notifications:",
                error
            );

        }
    }

    // Check immediately when the page loads.
    checkNotifications();

    // Check again every 5 seconds.
    setInterval(checkNotifications, 5000);

});