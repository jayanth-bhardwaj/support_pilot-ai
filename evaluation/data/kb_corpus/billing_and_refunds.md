# Billing, Subscriptions, and Refund Policy

## Subscription Plans and Billing Cycles

SupportPilot Cloud offers three subscription tiers: Starter ($29/seat/month), Pro ($69/seat/month), and Enterprise (custom annual contract starting at $149/seat/month). Monthly plans renew automatically on the same calendar day each month. Annual plans receive a 20% discount compared to monthly billing and are billed upfront for a 12-month term.

You can switch from monthly to annual billing at any time from **Workspace Settings > Billing > Plan**. When upgrading mid-cycle, unused days on your current billing cycle are automatically credited toward the upgraded invoice on a prorated basis. Downgrades take effect at the end of the current paid billing period.

## Adding and Removing Seats

Workspace admins can add seats immediately from **Workspace Settings > Billing > Seats**. New seats are billed on a prorated daily rate for the remainder of the current billing cycle. Seat reductions take effect on the next renewal date, and removed seats remain active until the end of the paid period.

## 14-Day Refund Policy

New Starter and Pro subscriptions (both monthly and annual) are eligible for a full 100% refund if requested within **14 calendar days** of the initial purchase date. Renewal charges and mid-cycle seat additions are non-refundable unless caused by a verified duplicate charge or billing system error.

To request a refund within the 14-day window:
1. Open the SupportPilot Help Widget or submit a ticket with category `billing` and intent `refund_request`.
2. Include your organization slug, invoice number (e.g., `INV-2026-XXXX`), and reason for cancellation.
3. Approved refunds are processed back to the original payment method within **5 to 7 business days**.

## Failed Payments and Dunning Schedule

If a scheduled card payment fails, SupportPilot triggers an automated dunning retry sequence:
- **Day 1**: First retry attempt and email notification sent to all workspace billing contacts.
- **Day 3**: Second retry attempt and in-app banner warning displayed to workspace admins.
- **Day 7**: Third retry attempt; workspace enters a 7-day grace period with read-only warnings.
- **Day 14**: Final retry attempt. If unpaid, the workspace is paused (API write operations and document ingestion are suspended, while existing data is retained for 60 days).

## Invoices, Tax IDs, and Enterprise Wire Transfers

All paid invoices are downloadable as PDFs from **Workspace Settings > Billing > Invoice History**. Admins can add a company legal name, billing address, and EU VAT or EIN tax ID; updates apply immediately to all future invoices. Enterprise customers with annual contracts over $10,000 may pay via ACH or wire transfer with **Net 30** payment terms.
