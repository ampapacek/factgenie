$(document).ready(function () {
    const sliders = $('.slider-crowdsourcing');

    sliders.each(function (index) {
        const sliderId = $(this).attr('id');
        const valueDisplayId = `${sliderId}-value`;

        // Set initial value
        $(`#${valueDisplayId}`).text($(`#${valueDisplayId}`).data('default-value'));

        // Update value on slider change
        $(this).on('input change', function () {
            $(`#${valueDisplayId}`).text($(this).val());
        });

        // A click or a key that acts on a range sets the slider even when the value does not change
        // (no input/change event is fired then). Tab, Shift etc. do not count.
        const rangeKeys = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown'];
        $(this).on('click keyup', function (event) {
            if (event.type === 'keyup' && !rangeKeys.includes(event.key)) {
                return;
            }
            $(`#${valueDisplayId}`).text($(this).val());
            $(this).trigger('change');
        });
    });
});