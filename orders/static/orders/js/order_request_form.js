
document.addEventListener("DOMContentLoaded", function () {
    const form = document.getElementById("orderRequestForm");

    if (!form) {
        return;
    }

    // =========================================
    // CUSTOM REASON DROPDOWN
    // =========================================

    const reasonSelect = document.getElementById("reason");
    const customReasonContainer =
        document.getElementById("customReasonContainer");
    const customReasonInput =
        document.getElementById("customReason");

    function toggleCustomReason() {
        if (!reasonSelect || !customReasonContainer || !customReasonInput) {
            return;
        }

        if (reasonSelect.value === "Other") {
            customReasonContainer.hidden = false;
            customReasonInput.required = true;
        } else {
            customReasonContainer.hidden = true;
            customReasonInput.required = false;
            customReasonInput.value = "";
        }
    }

    if (reasonSelect) {
        reasonSelect.addEventListener("change", toggleCustomReason);
        toggleCustomReason();
    }

    // =========================================
    // RETURN IMAGE PREVIEW AND VALIDATION
    // =========================================

    const returnImageInput =
        document.getElementById("returnImage");

    const previewContainer =
        document.getElementById("returnImagePreviewContainer");

    const previewImage =
        document.getElementById("returnImagePreview");

    const removeImageButton =
        document.getElementById("removeReturnImage");

    if (returnImageInput) {
        let previewUrl = "";

        returnImageInput.addEventListener("change", function () {
            const file = this.files[0];

            if (!file) {
                return;
            }

            const allowedTypes = [
                "image/jpeg",
                "image/png",
                "image/webp"
            ];

            if (!allowedTypes.includes(file.type)) {
                alert("Please select a JPG, PNG, or WEBP image.");
                this.value = "";
                previewContainer.hidden = true;
                return;
            }

            if (file.size > 5 * 1024 * 1024) {
                alert("Image size must be 5 MB or less.");
                this.value = "";
                previewContainer.hidden = true;
                return;
            }

            if (previewUrl) {
                URL.revokeObjectURL(previewUrl);
            }

            previewUrl = URL.createObjectURL(file);
            previewImage.src = previewUrl;
            previewContainer.hidden = false;
        });

        if (removeImageButton) {
            removeImageButton.addEventListener("click", function () {
                returnImageInput.value = "";
                previewImage.src = "";
                previewContainer.hidden = true;

                if (previewUrl) {
                    URL.revokeObjectURL(previewUrl);
                    previewUrl = "";
                }
            });
        }
    }

    // =========================================
    // CANCELLATION CONFIRMATION POPUP
    // =========================================

    if (form.dataset.requestType !== "cancel") {
        return;
    }

    const modal = document.getElementById("cancelConfirmModal");
    const confirmButton =
        document.getElementById("confirmCancellation");
    const backButton =
        document.getElementById("cancelGoBack");

    const refundInfo =
        document.getElementById("cancelRefundInfo");
    const refundAmount =
        document.getElementById("cancelRefundAmount");
    const unpaidInfo =
        document.getElementById("cancelUnpaidInfo");

    if (
        !modal ||
        !confirmButton ||
        !backButton ||
        !refundInfo ||
        !refundAmount ||
        !unpaidInfo
    ) {
        return;
    }

    let confirmed = false;
    let closeTimer = null;

    const isPaid = form.dataset.isPaid === "true";
    const amount = Number(form.dataset.refundAmount || 0);

    // Prepare the correct refund information.
    if (isPaid) {
        refundInfo.hidden = false;
        unpaidInfo.hidden = true;

        refundAmount.textContent = "₹" + amount.toLocaleString("en-IN", {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2
        });
    } else {
        refundInfo.hidden = true;
        unpaidInfo.hidden = false;
    }

    function openModal() {
        if (closeTimer) {
            clearTimeout(closeTimer);
            closeTimer = null;
        }

        modal.hidden = false;
        modal.setAttribute("aria-hidden", "false");

        requestAnimationFrame(function () {
            modal.classList.add("active");
            backButton.focus();
        });

        document.body.style.overflow = "hidden";
    }

    function closeModal() {
        modal.classList.remove("active");
        modal.setAttribute("aria-hidden", "true");

        document.body.style.overflow = "";

        closeTimer = setTimeout(function () {
            modal.hidden = true;
            closeTimer = null;
        }, 300);
    }

    // Intercept cancellation submission.
    form.addEventListener("submit", function (event) {
        if (confirmed) {
            return;
        }

        event.preventDefault();

        // Validate required fields before opening the popup.
        if (!form.checkValidity()) {
            form.reportValidity();
            return;
        }

        openModal();
    });

    // Customer chooses to go back.
    backButton.addEventListener("click", function () {
        closeModal();
    });

    // Close when clicking outside the modal.
    modal.addEventListener("click", function (event) {
        if (event.target === modal) {
            closeModal();
        }
    });

    // Close using Escape.
    document.addEventListener("keydown", function (event) {
        if (
            event.key === "Escape" &&
            !modal.hidden
        ) {
            closeModal();
        }
    });

    // Customer confirms cancellation.
    confirmButton.addEventListener("click", function () {
        if (confirmed) {
            return;
        }

        confirmed = true;

        confirmButton.disabled = true;
        confirmButton.textContent = "Processing...";

        // Submit the original form without reopening the popup.
        form.submit();
    });
});
