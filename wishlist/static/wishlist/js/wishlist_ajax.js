
document.addEventListener("DOMContentLoaded", function () {

    const wishlistGrid = document.querySelector("[data-wishlist-grid]");
    const wishlistEmpty = document.querySelector("[data-wishlist-empty]");

    /*
     * Create the notification container.
     */
    let toastContainer = document.querySelector(
        ".wishlist-toast-container"
    );

    if (!toastContainer) {
        toastContainer = document.createElement("div");
        toastContainer.className = "wishlist-toast-container";
        toastContainer.setAttribute("aria-live", "polite");
        toastContainer.setAttribute("aria-atomic", "true");
        document.body.appendChild(toastContainer);
    }


    /*
     * Show wishlist success/error notifications.
     */
    function showWishlistToast(message, type = "success") {

        const toast = document.createElement("div");

        toast.className = `wishlist-toast wishlist-toast-${type}`;

        const icon = document.createElement("i");

        icon.className = type === "success"
            ? "fa-solid fa-circle-check"
            : "fa-solid fa-circle-exclamation";

        const text = document.createElement("span");
        text.textContent = message;

        toast.appendChild(icon);
        toast.appendChild(text);

        toastContainer.appendChild(toast);

        requestAnimationFrame(function () {
            toast.classList.add("show");
        });

        setTimeout(function () {
            toast.classList.remove("show");

            setTimeout(function () {
                toast.remove();
            }, 300);

        }, 3000);
    }


    /*
     * Update the wishlist count in the header.
     */
    function updateWishlistCount(count) {

        const wishlistLink = document.querySelector(
            '.header-icon[aria-label="Wishlist"]'
        );

        if (!wishlistLink) {
            return;
        }

        let countBadge = wishlistLink.querySelector(".wishlist-count");

        if (count > 0) {

            if (!countBadge) {
                countBadge = document.createElement("span");
                countBadge.className = "wishlist-count";
                wishlistLink.appendChild(countBadge);
            }

            countBadge.textContent = count;

        } else if (countBadge) {

            countBadge.remove();

        }
    }


    /*
     * Update the heart button after adding/removing.
     */
    function updateWishlistButton(form, isWishlisted) {

        const button = form.querySelector(
            ".wishlist-button, .product-wishlist-button"
        );

        if (!button) {
            return;
        }

        const icon = button.querySelector("i");

        form.dataset.wishlisted = isWishlisted ? "true" : "false";

        form.action = isWishlisted
            ? form.dataset.removeUrl
            : form.dataset.addUrl;

        if (icon) {
            icon.classList.toggle("fa-solid", isWishlisted);
            icon.classList.toggle("fa-regular", !isWishlisted);
        }

        button.classList.toggle("active", isWishlisted);
        button.classList.toggle("wishlist-added", isWishlisted);

        const productName = form.closest(
            ".shop-product-card, .product-information"
        )?.querySelector("h3, .product-name")?.textContent.trim();

        const label = productName || "product";

        button.setAttribute(
            "aria-label",
            isWishlisted
                ? `Remove ${label} from wishlist`
                : `Add ${label} to wishlist`
        );

        button.setAttribute(
            "title",
            isWishlisted
                ? "Remove from wishlist"
                : "Add to wishlist"
        );

        if (button.classList.contains("product-wishlist-button")) {
            button.innerHTML = `
                <i class="${isWishlisted ? "fa-solid" : "fa-regular"} fa-heart"></i>
                ${isWishlisted ? "Remove from Wishlist" : "Add to Wishlist"}
            `;
        }
    }


    /*
     * Remove a product card from the wishlist page.
     */
    function removeWishlistCard(form) {

        const card = form.closest("[data-wishlist-card]");

        if (card) {
            card.classList.add("wishlist-card-removing");

            setTimeout(function () {
                card.remove();

                if (
                    wishlistGrid &&
                    wishlistGrid.querySelectorAll("[data-wishlist-card]").length === 0
                ) {
                    wishlistGrid.hidden = true;

                    if (wishlistEmpty) {
                        wishlistEmpty.hidden = false;
                    }
                }

            }, 250);
        }
    }


    /*
     * Handle all wishlist forms through one event listener.
     */
    document.addEventListener("submit", async function (event) {

        const form = event.target.closest("[data-wishlist-form]");

        if (!form) {
            return;
        }

        event.preventDefault();

        const button = form.querySelector("button[type='submit']");

        if (!button || button.disabled) {
            return;
        }

        const isRemoveOnly = form.hasAttribute("data-remove-only");
        const wasWishlisted = form.dataset.wishlisted === "true";

        const originalHTML = button.innerHTML;

        button.disabled = true;
        button.classList.add("wishlist-loading");

        try {

            const response = await fetch(form.action, {
                method: "POST",
                body: new FormData(form),
                headers: {
                    "X-Requested-With": "XMLHttpRequest",
                    "Accept": "application/json"
                },
                credentials: "same-origin"
            });

            /*
             * Handle login redirects.
             */
            if (response.redirected) {
                window.location.href = response.url;
                return;
            }

            const data = await response.json();

            if (!response.ok || !data.success) {
                throw new Error(
                    data.message || "Unable to update wishlist."
                );
            }

            /*
             * Update header count.
             */
            if (typeof data.wishlist_count === "number") {
                updateWishlistCount(data.wishlist_count);
            }

            /*
             * Remove-only form: wishlist page.
             */
            if (isRemoveOnly) {

                removeWishlistCard(form);

            } else {

                /*
                 * Toggle form: shop and product detail.
                 */
                updateWishlistButton(form, !wasWishlisted);

            }
            showWishlistToast(
                data.message || "Wishlist updated successfully.",
                isRemoveOnly || wasWishlisted ? "error" : "success"
            );

        } catch (error) {

            console.error("Wishlist AJAX error:", error);

            showWishlistToast(
                error.message || "Something went wrong. Please try again.",
                "error"
            );

            button.innerHTML = originalHTML;

        } finally {

            button.disabled = false;
            button.classList.remove("wishlist-loading");

        }

    });

});
