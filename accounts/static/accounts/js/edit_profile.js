
"use strict";

document.addEventListener("DOMContentLoaded", function () {

    const imageInput = document.getElementById("profile_image");
    const imagePreview = document.getElementById("profileImagePreview");
    const imagePlaceholder = document.getElementById("profileImagePlaceholder");
    const removeButton = document.getElementById("removeProfileImageButton");
    const removeSavedImageForm = document.getElementById(
        "removeSavedProfileImageForm"
    );

    if (
        !imageInput ||
        !imagePreview ||
        !imagePlaceholder ||
        !removeButton ||
        !removeSavedImageForm
    ) {
        return;
    }

    // Previously saved profile image
    const originalImageUrl = imagePreview.dataset.originalImage || "";
    const hasSavedImage = Boolean(originalImageUrl);

    let previewUrl = null;


    // -----------------------------------------
    // UPDATE REMOVE BUTTON VISIBILITY
    // -----------------------------------------

    function updateRemoveButton() {

        const hasSelectedImage = imageInput.files.length > 0;

        removeButton.hidden = !(hasSelectedImage || hasSavedImage);

    }


    // -----------------------------------------
    // RESTORE ORIGINAL PROFILE IMAGE
    // -----------------------------------------

    function restoreOriginalImage() {

        if (hasSavedImage) {

            imagePreview.src = originalImageUrl;
            imagePreview.hidden = false;
            imagePlaceholder.hidden = true;

        } else {

            imagePreview.src = "";
            imagePreview.hidden = true;
            imagePlaceholder.hidden = false;

        }

    }


    // -----------------------------------------
    // SELECT IMAGE AND SHOW PREVIEW
    // -----------------------------------------

    imageInput.addEventListener("change", function () {

        const file = this.files[0];

        if (!file) {
            updateRemoveButton();
            return;
        }

        // Validate selected file
        if (!file.type.startsWith("image/")) {

            alert("Please select a valid image file.");

            this.value = "";

            restoreOriginalImage();
            updateRemoveButton();

            return;
        }

        // Release previous preview URL
        if (previewUrl) {

            URL.revokeObjectURL(previewUrl);
            previewUrl = null;

        }

        // Create temporary preview
        previewUrl = URL.createObjectURL(file);

        imagePreview.src = previewUrl;
        imagePreview.hidden = false;

        imagePlaceholder.hidden = true;

        updateRemoveButton();

    });


    // -----------------------------------------
    // REMOVE PROFILE IMAGE
    // -----------------------------------------

    removeButton.addEventListener("click", function () {

        // CASE 1: REMOVE SELECTED IMAGE

        if (imageInput.files.length > 0) {

            // Clear selected file
            imageInput.value = "";

            // Release temporary preview
            if (previewUrl) {

                URL.revokeObjectURL(previewUrl);
                previewUrl = null;

            }

            // Restore saved image or default avatar
            restoreOriginalImage();

            updateRemoveButton();

            return;

        }


        // CASE 2: REMOVE EXISTING SAVED IMAGE

        if (hasSavedImage) {

            const confirmed = window.confirm(
                "Are you sure you want to remove your profile picture?"
            );

            if (confirmed) {
                removeSavedImageForm.requestSubmit();
            }

        }

    });


    // -----------------------------------------
    // INITIAL STATE
    // -----------------------------------------

    updateRemoveButton();


    // -----------------------------------------
    // CLEAN UP TEMPORARY IMAGE URL
    // -----------------------------------------

    window.addEventListener("beforeunload", function () {

        if (previewUrl) {

            URL.revokeObjectURL(previewUrl);
            previewUrl = null;

        }

    });

});
