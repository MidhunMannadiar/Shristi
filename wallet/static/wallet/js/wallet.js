
(function () {
    "use strict";

    const form = document.getElementById("wallet-topup-form");
    const button = document.getElementById("wallet-topup-button");
    const amountInput = document.getElementById("wallet-topup-amount");
    const message = document.getElementById("wallet-topup-message");

    const successOverlay = document.getElementById("wallet-success-overlay");
    const successAmount = document.getElementById("wallet-success-amount");
    const successButton = document.getElementById("wallet-success-button");

    if (!form || !button || !amountInput || !message) {
        return;
    }

    function showMessage(text, type) {
        message.textContent = text;
        message.className = "wallet-topup-message " + type;
    }

    function setLoading(isLoading) {
        button.disabled = isLoading;
        button.textContent = isLoading ? "Please wait..." : "Add Money";
    }

    function showSuccessAnimation(amountInPaise) {
        if (!successOverlay || !successAmount) {
            showMessage("Money added successfully!", "success");
            window.location.reload();
            return;
        }

        const amountInRupees = (amountInPaise / 100).toFixed(2);

        successAmount.textContent = "+₹" + amountInRupees;

        successOverlay.hidden = false;

        document.body.style.overflow = "hidden";
    }

    if (successButton) {
        successButton.addEventListener("click", function () {
            window.location.reload();
        });
    }

    async function createTopupOrder(formData) {
        const response = await fetch(form.dataset.createUrl, {
            method: "POST",
            body: formData,
            credentials: "same-origin",
            headers: {
                "X-Requested-With": "XMLHttpRequest"
            }
        });

        const data = await response.json();

        if (!response.ok || !data.success) {
            throw new Error(data.message || "Unable to create payment order.");
        }

        return data;
    }

    async function verifyTopup(paymentResponse, topupId) {
        const formData = new FormData();

        formData.append(
            "csrfmiddlewaretoken",
            form.querySelector('[name="csrfmiddlewaretoken"]').value
        );

        formData.append("topup_id", topupId);
        formData.append("razorpay_order_id", paymentResponse.razorpay_order_id);
        formData.append("razorpay_payment_id", paymentResponse.razorpay_payment_id);
        formData.append("razorpay_signature", paymentResponse.razorpay_signature);

        const response = await fetch(form.dataset.verifyUrl, {
            method: "POST",
            body: formData,
            credentials: "same-origin",
            headers: {
                "X-Requested-With": "XMLHttpRequest"
            }
        });

        const data = await response.json();

        if (!response.ok || !data.success) {
            throw new Error(data.message || "Payment verification failed.");
        }

        return data;
    }

    form.addEventListener("submit", async function (event) {
        event.preventDefault();

        if (!form.reportValidity()) {
            return;
        }

        if (typeof Razorpay === "undefined") {
            showMessage(
                "Razorpay Checkout could not be loaded. Please refresh and try again.",
                "error"
            );
            return;
        }

        setLoading(true);
        showMessage("", "");

        try {
            const formData = new FormData(form);
            const orderData = await createTopupOrder(formData);

            const options = {
                key: orderData.key_id,
                amount: orderData.amount,
                currency: orderData.currency,
                name: orderData.name,
                description: orderData.description,
                order_id: orderData.order_id,

                handler: async function (paymentResponse) {
                    showMessage("Verifying your payment...", "info");

                    try {
                        await verifyTopup(
                            paymentResponse,
                            orderData.topup_id
                        );

                        // Show animation only after server verification succeeds.
                        showSuccessAnimation(orderData.amount);

                    } catch (error) {
                        showMessage(
                            "Payment verification could not be completed. Please contact support and provide payment ID: " +
                            paymentResponse.razorpay_payment_id,
                            "error"
                        );

                        setLoading(false);
                    }
                },

                modal: {
                    ondismiss: function () {
                        setLoading(false);

                        showMessage(
                            "Payment window closed. No wallet credit was made.",
                            "info"
                        );
                    }
                },

                theme: {
                    color: "#755B46"
                }
            };

            const razorpay = new Razorpay(options);

            razorpay.on("payment.failed", function (response) {
                const errorMessage =
                    response.error && response.error.description
                        ? response.error.description
                        : "Payment failed. Please try again.";

                showMessage(errorMessage, "error");
                setLoading(false);
            });

            razorpay.open();

        } catch (error) {
            showMessage(error.message, "error");
            setLoading(false);
        }
    });

})();
