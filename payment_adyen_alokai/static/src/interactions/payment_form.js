import { _t } from '@web/core/l10n/translation';
import { patch } from '@web/core/utils/patch';

import { PaymentForm } from '@payment/interactions/payment_form';

// Adyen wallets, paid with Odoo's "Pay" button like the other Adyen payment methods.
const ADYEN_WALLET_CODES = ['apple_pay', 'google_pay'];

patch(PaymentForm.prototype, {

    setup() {
        super.setup();
        this.adyenUnavailableWallets = new Set(); // Payment option ids of the unusable wallets.
    },

    // #=== DOM MANIPULATION ===#

    /**
     * Tell the shopper when the selected wallet cannot be used on this device or browser.
     *
     * Apple Pay only exists in Safari with a card in Wallet and over HTTPS, Google Pay only
     * where the browser supports it. Core mounts the component anyway; Adyen's
     * `isAvailable()` says whether it can be used.
     *
     * @override method from payment_adyen
     * @private
     * @param {number} providerId - The id of the selected payment option's provider.
     * @param {string} providerCode - The code of the selected payment option's provider.
     * @param {number} paymentOptionId - The id of the selected payment option
     * @param {string} paymentMethodCode - The code of the selected payment method, if any.
     * @param {string} flow - The online payment flow of the selected payment option
     * @return {void}
     */
    async _prepareInlineForm(providerId, providerCode, paymentOptionId, paymentMethodCode, flow) {
        const isAdyenWallet = (
            providerCode === 'adyen'
            && flow !== 'token'
            && ADYEN_WALLET_CODES.includes(paymentMethodCode)
        );
        const alreadyMounted = Boolean(this.adyenComponents[paymentOptionId]);
        await super._prepareInlineForm(...arguments);
        if (!isAdyenWallet || alreadyMounted) {
            return;
        }

        const walletComponent = this.adyenComponents[paymentOptionId];
        if (!walletComponent) {
            return; // Core could not create the component and already showed the error.
        }
        try {
            await this.waitFor(walletComponent.isAvailable());
        } catch {
            this.adyenUnavailableWallets.add(paymentOptionId);
            const radio = document.querySelector('input[name="o_payment_radio"]:checked');
            const inlineForm = this._getInlineForm(radio);
            const adyenContainer = inlineForm.querySelector('[name="o_adyen_component_container"]');
            adyenContainer.textContent = _t(
                "This payment method is not available on this device or browser."
            );
        }
    },

    // #=== PAYMENT FLOW ===#

    /**
     * Open the wallet's payment sheet from Odoo's "Pay" button.
     *
     * Core checks `isValid` right after `submit()`. A wallet's `submit()` only opens its
     * payment sheet: Google Pay is valid only once the shopper has paid in it, so core would
     * show "Incorrect payment details" over the open sheet. The wallets skip that check; their
     * errors and cancellation come back through `_adyenOnError`.
     *
     * @override method from payment_adyen
     * @private
     * @param {string} providerCode - The code of the selected payment option's provider.
     * @param {number} paymentOptionId - The id of the payment option handling the transaction.
     * @param {string} paymentMethodCode - The code of the selected payment method, if any.
     * @param {string} flow - The online payment flow of the transaction.
     * @return {void}
     */
    async _initiatePaymentFlow(providerCode, paymentOptionId, paymentMethodCode, flow) {
        const isAdyenWallet = (
            providerCode === 'adyen'
            && flow !== 'token'
            && ADYEN_WALLET_CODES.includes(paymentMethodCode)
        );
        if (!isAdyenWallet) {
            await super._initiatePaymentFlow(...arguments);
            return;
        }

        if (this.adyenUnavailableWallets.has(paymentOptionId)) {
            this._displayErrorDialog(
                _t("Payment processing failed"),
                _t("This payment method is not available on this device or browser."),
            );
            this._enableButton();
            return;
        }
        if (!this.adyenComponents[paymentOptionId]) {  // Component creation failed.
            this._enableButton();
            return;
        }

        this.adyenComponents[paymentOptionId].submit();
    },

    /**
     * Handle the errors of the Adyen wallets without Adyen's technical messages.
     *
     * Closing the Apple Pay or Google Pay sheet is reported as a 'CANCEL' error: the shopper
     * simply did not pay, so the "Pay" button is given back without an error. Any other wallet
     * error (e.g. Apple refusing the merchant validation: "ApplePay - Something went wrong on
     * ApplePayService") gets a message asking to choose another payment method.
     *
     * @override method from payment_adyen
     * @private
     * @param {object} error - The error in the component.
     * @return {void}
     */
    _adyenOnError(error) {
        const radio = document.querySelector('input[name="o_payment_radio"]:checked');
        const paymentMethodCode = radio && this._getPaymentMethodCode(radio);
        if (!ADYEN_WALLET_CODES.includes(paymentMethodCode)) {
            super._adyenOnError(...arguments);
            return;
        }

        console.warn('Adyen wallet error:', error);
        if (error.name !== 'CANCEL') {
            this._displayErrorDialog(
                _t("Payment processing failed"),
                _t("This payment method could not be used. Please choose another payment method."),
            );
        }
        this._enableButton();
    },

});
