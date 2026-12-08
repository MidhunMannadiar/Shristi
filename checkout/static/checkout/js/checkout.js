
document.addEventListener("DOMContentLoaded", function () {

    const addressCards = document.querySelectorAll(
        ".checkout-address-card"
    );

    addressCards.forEach(function (card) {

        const radio = card.querySelector(
            'input[type="radio"]'
        );

        // Highlight the selected address.
        if (radio.checked) {
            card.classList.add("selected");
        }

        // Update selection when the customer clicks a card.
        card.addEventListener("click", function (event) {

            // Do not select the address when clicking Edit.
            if (event.target.closest(".edit-address-link")) {
                return;
            }

            radio.checked = true;

            addressCards.forEach(function (otherCard) {
                otherCard.classList.remove("selected");
            });

            card.classList.add("selected");

        });

    });

});

