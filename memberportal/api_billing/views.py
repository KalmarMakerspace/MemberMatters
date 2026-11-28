from asgiref.sync import sync_to_async
from django.http import HttpRequest

from profile.models import Profile
from api_admin_tools.models import *

from rest_framework import status, permissions
from rest_framework.response import Response
from rest_framework.views import APIView

import stripe
import logging
from services.canvas import Canvas
from services.moodle_integration import (
    moodle_get_course_activity_completion_status,
    moodle_get_user_from_email,
)
from services.emails import send_email_to_admin
from constance import config
from django.db.utils import OperationalError
from sentry_sdk import capture_exception
from django.utils import timezone

logger = logging.getLogger("billing")


class StripeAPIView(APIView):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not config.ENABLE_STRIPE:
            return

        try:
            stripe.api_key = config.STRIPE_SECRET_KEY
        except OperationalError as error:
            capture_exception(error)


class MemberBucksAddCard(StripeAPIView):
    """
    get: gets the client secret used to add new card details.
    post: saves the customers card details.
    """

    def get(self, request):
        profile = request.user.profile
        customer_exists = True

        # check that the customer exists and isn't deleted
        if profile.stripe_customer_id:
            try:
                customer = stripe.Customer.retrieve(profile.stripe_customer_id)
                if customer.get("deleted") or not customer:
                    customer_exists = False

            except stripe.error.InvalidRequestError as error:
                # Invalid parameters were supplied to Stripe's API
                capture_exception(error)

                # if the customer doesn't exist then remove the Stripe customer id
                if error.http_status == 404:
                    profile.stripe_customer_id = None
                    profile.save()

                    customer_exists = False

        else:
            customer_exists = False

        if not customer_exists:
            try:
                request.user.log_event(
                    "Attempting to create stripe customer.", "stripe"
                )
                customer = stripe.Customer.create(
                    email=request.user.email,
                    name=profile.get_full_name(),
                    phone=profile.phone,
                )

                profile.stripe_customer_id = customer.id
                profile.save()

                request.user.log_event(
                    f"Created stripe customer {request.user.profile.get_full_name()} (Stripe ID: {customer.id}).",
                    "stripe",
                )

                intent = stripe.SetupIntent.create(customer=profile.stripe_customer_id)

                return Response({"clientSecret": intent.client_secret})

            except stripe.error.StripeError as e:
                request.user.log_event(
                    "Unknown stripe while saving payment details.",
                    "stripe",
                    request,
                )
                capture_exception(e)

                return Response(
                    {
                        "success": False,
                        "message": str(e),
                    },
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

            except Exception as e:
                request.user.log_event(
                    "Unknown other error while saving payment details.",
                    "stripe",
                    request,
                )
                capture_exception(e)
                return Response(
                    {
                        "success": False,
                        "message": "Unknown error (unrelated to stripe).",
                    },
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

        else:
            intent = stripe.SetupIntent.create(customer=profile.stripe_customer_id)

            return Response({"clientSecret": intent.client_secret})

    def post(self, request):
        profile = request.user.profile
        payment_method_id = request.data.get("paymentMethodId")

        payment_method = stripe.PaymentMethod.retrieve(payment_method_id)

        profile.stripe_card_last_digits = payment_method["card"]["last4"]
        profile.stripe_card_expiry = f"{str(payment_method['card']['exp_month']).zfill(2)}/{str(payment_method['card']['exp_year'])}"
        profile.stripe_payment_method_id = payment_method_id
        profile.save()

        # attached the payment method to the customer
        stripe.PaymentMethod.attach(
            payment_method_id,
            customer=profile.stripe_customer_id,
        )
        # Set the default payment method on the customer
        stripe.Customer.modify(
            profile.stripe_customer_id,
            invoice_settings={
                "default_payment_method": payment_method_id,
            },
        )

        subject = f"Du har lagt till ett betalkort till ditt {config.SITE_OWNER} konto."

        try:
            request.user.email_notification(
                subject,
                "Dina kortdetaljer är säkert lagrade hos Stripe "
                "och finns inte lagrat i vårt system. Du "
                "kan ta bort detta kort när du vill via "
                f"{config.SITE_NAME}.",
            )
        except Exception as e:
            capture_exception(e)
            return Response(
                {"message": "error.postmarkNotConfigured"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response()

    def delete(self, request):
        profile = request.user.profile

        if profile.stripe_payment_method_id:
            stripe.PaymentMethod.detach(profile.stripe_payment_method_id)

        profile.stripe_payment_method_id = ""
        profile.stripe_card_last_digits = ""
        profile.stripe_card_expiry = ""
        profile.save()
        return Response()


class MemberTiers(StripeAPIView):
    """
    get: gets a list of all membership tiers.
    """

    def get(self, request):
        tiers = MemberTier.objects.filter(visible=True)
        formatted_tiers = []

        for tier in tiers:
            plans = []

            for plan in tier.plans.filter(visible=True):
                plans.append(plan.get_object())

            formatted_tiers.append(tier.get_object())

        return Response(formatted_tiers)


class PaymentPlanSignup(StripeAPIView):
    """
    post: attempts to sign the member up to a new payment plan.
    """

    def create_subscription(
        self, request: HttpRequest, new_plan: PaymentPlan, attempts: int = 0
    ):
        attempts += 1

        if attempts > 3:
            request.user.log_event(
                "Too many attempts while creating subscription.",
                "stripe",
                "",
            )
            return Response(
                {
                    "success": False,
                    "message": None,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        try:
            return stripe.Subscription.create(
                customer=request.user.profile.stripe_customer_id,
                items=[
                    {"price": new_plan.stripe_id},
                ],
            )

        except stripe.error.InvalidRequestError as e:
            capture_exception(e)
            error = e.json_body.get("error")

            if (
                error["code"] == "resource_missing"
                and "default payment method" in error["message"]
            ):
                request.user.log_event(
                    "InvalidRequestError (missing default payment method) from Stripe while creating subscription.",
                    "stripe",
                    error,
                )

                # try to set the default and try again
                stripe.Customer.modify(
                    request.user.profile.stripe_customer_id,
                    invoice_settings={
                        "default_payment_method": request.user.profile.stripe_payment_method_id,
                    },
                )

                return self.create_subscription(attempts)

            if (
                error["code"] == "resource_missing"
                and "a similar object exists in live mode" in error["message"]
            ):
                request.user.log_event(
                    "InvalidRequestError (used test key with production object) from Stripe while "
                    "creating subscription.",
                    "stripe",
                    error,
                )

                return Response(
                    {
                        "success": False,
                        "message": error["message"],
                    },
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )

            else:
                request.user.log_event(
                    "InvalidRequestError from Stripe while creating subscription.",
                    "stripe",
                    error,
                )
                return Response(
                    {
                        "success": False,
                        "message": None,
                    },
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )

        except Exception as e:
            request.user.log_event(
                "InvalidRequestError from Stripe while creating subscription.",
                "stripe",
                e,
            )
            capture_exception(e)
            return Response(
                {
                    "success": False,
                    "message": None,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def post(self, request, plan_id):
        current_plan = request.user.profile.membership_plan
        new_plan = PaymentPlan.objects.get(pk=plan_id)

        if current_plan:
            return Response({"success": False}, status=status.HTTP_409_CONFLICT)

        new_subscription = self.create_subscription(request, new_plan)

        try:
            if new_subscription.status == "active":
                request.user.profile.stripe_subscription_id = new_subscription.id
                request.user.profile.membership_plan = new_plan
                request.user.profile.subscription_status = "active"
                request.user.profile.save()

                request.user.log_event(
                    "Successfully created subscription in Stripe.",
                    "stripe",
                    "",
                )

                return Response({"success": True})

            elif new_subscription.status == "incomplete":
                # if we got here, that means the subscription wasn't successfully created
                request.user.log_event(
                    f"Failed to create subscription in Stripe with status {new_subscription.status}.",
                    "stripe",
                    "",
                )

                return Response(
                    {"success": True, "message": "signup.subscriptionFailed"}
                )

            else:
                request.user.log_event(
                    f"Failed to create subscription in Stripe with status {new_subscription.status}.",
                    "stripe",
                    "",
                )
                return Response({"success": True})

        except KeyError as e:
            capture_exception(e)
            return new_subscription or e


class CanSignup(APIView):
    """
    get: checks if the member is eligible to signup, and what actions they need to complete.
    """

    def get(self, request):
        return Response(request.user.profile.can_signup())


class AssignAccessCard(APIView):
    """
    post: assigns the access card to the member.
    """

    def post(self, request):
        profile = request.user.profile
        profile.rfid = request.data["accessCard"]
        profile.save()

        return Response({"success": True})


class CheckInductionStatus(APIView):
    """
    post: checks if the member has completed the induction (via the canvas/moodle API).
    """

    def post(self, request):
        if "induction" not in request.user.profile.can_signup()["requiredSteps"]:
            return Response({"success": True, "score": 0, "notRequired": True})

        score = 0

        if config.MOODLE_INDUCTION_ENABLED:
            user_id = moodle_get_user_from_email(request.user.email).get("id")
            activities = moodle_get_course_activity_completion_status(
                config.MOODLE_INDUCTION_COURSE_ID, user_id
            )
            score = activities["percentage_completed"]

        elif config.CANVAS_INDUCTION_ENABLED:
            try:
                canvas_api = Canvas()
            except OperationalError as error:
                capture_exception(error)
                logger.error(error)
                return Response({"success": False, "score": 0})

            score = (
                canvas_api.get_student_score_for_course(
                    config.CANVAS_INDUCTION_COURSE_ID, request.user.email
                )
                or 0
            )

        try:
            if score or config.MIN_INDUCTION_SCORE == 0:
                induction_passed = score >= config.MIN_INDUCTION_SCORE

                if induction_passed:
                    request.user.profile.update_last_induction()

                    return Response({"success": True, "score": score})
            return Response({"success": False, "score": score})

        except Exception as e:
            capture_exception(e)
            logger.error(e)
            return Response({"success": False, "score": 0, "error": str(e)})


class CompleteSignup(StripeAPIView):
    """
    post: completes the member's signup if they have completed all requirements and enables access
    """

    def post(self, request):
        member_profile = request.user.profile

        if member_profile.subscription_status != "active":
            return Response(
                {
                    "success": False,
                    "message": "signup.requirementsNotMet",
                    "items": ["No active subscription found."],
                }
            )

        signupCheck = member_profile.can_signup()

        if signupCheck["success"]:
            # give default door/interlock access before activating, so the
            # device sync in activate() includes the new doors
            member_profile.grant_default_access()
            member_profile.activate()

            member_profile.user.email_membership_application()
            member_profile.user.email_welcome()

            return Response({"success": True})

        return Response(
            {
                "success": False,
                "message": "signup.requirementsNotMet",
                "items": signupCheck["requiredSteps"],
            }
        )


class SkipSignup(APIView):
    """
    post: skips the billing/tier signup process if they just want an account
    """

    def post(self, request):
        if not config.ENABLE_ACCOUNT_ONLY_SIGNUP:
            return Response({"success": False}, status=status.HTTP_403_FORBIDDEN)

        request.user.profile.set_account_only()

        return Response({"success": True})


class SubscriptionInfo(StripeAPIView):
    """
    get: retrieves information about the members subscription.
    """

    def get(self, request):
        current_plan = request.user.profile.membership_plan

        if not current_plan or not request.user.profile.stripe_subscription_id:
            return Response({"success": False})

        else:
            s = stripe.Subscription.retrieve(
                request.user.profile.stripe_subscription_id,
            )

            if s:
                subscription = {
                    "billingCycleAnchor": s.billing_cycle_anchor,
                    "currentPeriodEnd": s.current_period_end,
                    "cancelAt": s.cancel_at,
                    "cancelAtPeriodEnd": s.cancel_at_period_end,
                    "startDate": s.start_date,
                    "membershipTier": request.user.profile.membership_plan.member_tier.get_object(),
                    "membershipPlan": request.user.profile.membership_plan.get_object(),
                }
                return Response({"success": True, "subscription": subscription})

            return Response({"success": False})


class PaymentPlanResumeCancel(StripeAPIView):
    """
    post: attempts to cancel a member's payment plan.
    """

    def post(self, request, resume):
        current_plan = request.user.profile.membership_plan
        resume = True if resume == "resume" else False

        if not current_plan:
            request.user.log_event(
                "Member tried to modify nonexistant membership plan.", "stripe"
            )
            return Response(
                {"success": False, "message": "paymentPlan.notExists"},
                status=status.HTTP_404_NOT_FOUND,
            )

        else:
            if resume and not request.user.profile.stripe_subscription_id:
                request.user.log_event(
                    "Member tried to resume a payment plan that doesn't exist - creating it.",
                    "stripe",
                )
                new_subscription = PaymentPlanSignup().create_subscription(
                    request, current_plan
                )

                try:
                    if new_subscription.status == "active":
                        request.user.profile.stripe_subscription_id = (
                            new_subscription.id
                        )
                        request.user.profile.subscription_status = "active"
                        request.user.profile.save()

                        request.user.log_event(
                            "Successfully created subscription in Stripe.",
                            "stripe",
                            "",
                        )

                        return Response({"success": True})

                    elif new_subscription.status == "incomplete":
                        # if we got here, that means the subscription wasn't successfully created
                        request.user.log_event(
                            f"Failed to create subscription in Stripe with status {new_subscription.status}.",
                            "stripe",
                            "",
                        )

                        return Response(
                            {"success": True, "message": "signup.subscriptionFailed"}
                        )

                    else:
                        request.user.log_event(
                            f"Failed to create subscription in Stripe with status {new_subscription.status}.",
                            "stripe",
                            "",
                        )
                        return Response({"success": True})

                except KeyError as e:
                    capture_exception(e)
                    return new_subscription or e

            elif resume:
                modified_subscription = stripe.Subscription.modify(
                    request.user.profile.stripe_subscription_id,
                    cancel_at_period_end=False,
                )

                if not modified_subscription.cancel_at_period_end:
                    request.user.profile.subscription_status = "active"
                    request.user.profile.save()
                    subject = f"{request.user.get_full_name()} har återtagit sin begäran om att avbryta sitt labbmedlemskap."
                    send_email_to_admin(
                        subject=subject,
                        template_vars={
                            "title": subject,
                            "message": subject,
                        },
                        user=request.user,
                        reply_to=request.user.email,
                    )
                    request.user.log_event(
                        subject,
                        "stripe",
                    )
                    return Response({"success": True})

                else:
                    subject = f"{request.user.get_full_name()} försökte återuppta sitt avbrutna labbmedlemskap men det misslyckades."
                    send_email_to_admin(
                        subject=subject,
                        template_vars={
                            "title": subject,
                            "message": subject,
                        },
                        user=request.user,
                        reply_to=request.user.email,
                    )
                    request.user.log_event(
                        subject,
                        "stripe",
                    )

            else:
                modified_subscription = stripe.Subscription.modify(
                    request.user.profile.stripe_subscription_id,
                    cancel_at_period_end=True,
                )

                if modified_subscription.cancel_at_period_end == True:
                    request.user.profile.subscription_status = "cancelling"
                    request.user.profile.save()
                    subject = f"{request.user.get_full_name()} har sagt upp sitt labbmedlemskap."
                    description = "Ingen åtgärd behövs, abonnemanget kommer automatiskt att avslutas när betalperioden tar slut."

                    send_email_to_admin(
                        subject=subject,
                        template_vars={
                            "title": subject,
                            "message": description,
                        },
                        user=request.user,
                        reply_to=request.user.email,
                    )

                    subject = "Du har begärt att avbryta ditt labbmedlemsskap."
                    description = "Ingen ytterligare åtgärd behövs, abonnemanget kommer automatiskt att avslutas när betalperioden tar slut. Du kan återuppta ditt medlemskap när som helst från medlemsportalen."
                    request.user.email_notification(subject, description)

                    request.user.log_event(
                        subject,
                        "stripe",
                    )
                    return Response({"success": True})

                else:
                    subject = f"{request.user.get_full_name()} försökte avbryta sitt labbmedlemskap men det misslyckades."

                    send_email_to_admin(
                        subject=subject,
                        template_vars={
                            "title": subject,
                            "message": "Det är oklart vad som hände, du bör kontrollera Stripe och sen kontakta medlemmen.",
                        },
                        user=request.user,
                        reply_to=request.user.email,
                    )
                    request.user.log_event(
                        subject,
                        "stripe",
                    )

            return Response({"success": False})


class StripeWebhook(StripeAPIView):
    """
    post: processes a Stripe webhook event.
    """

    permission_classes = (permissions.AllowAny,)

    def post(self, request):
        webhook_secret = config.STRIPE_WEBHOOK_SECRET
        body = request.body
        request_data = request.data

        if webhook_secret:
            # Retrieve the event by verifying the signature if webhook signing is configured.
            signature = request.headers.get("stripe-signature")
            try:
                event = stripe.Webhook.construct_event(
                    payload=body, sig_header=signature, secret=webhook_secret
                )
                data = event["data"]
            except Exception as e:
                logger.error(e)
                capture_exception(e)
                return Response({"error": "Error validating Stripe signature."})

            # Get the type of webhook event sent - used to check the status of PaymentIntents.
            event_type = event["type"]
        else:
            data = request_data["data"]
            event_type = request_data["type"]

        data = data["object"]
        try:
            member_profile = Profile.objects.get(stripe_customer_id=data["customer"])

        except Profile.DoesNotExist as e:
            capture_exception(e)
            return Response()

        # Just in case the linked Stripe account also processes other payments we should just ignore a non existent
        # customer.
        if not member_profile:
            return Response()

        if event_type == "invoice.paid":
            invoice_status = data["status"]

            member_profile.user.log_event("Membership payment received.", "stripe")

            if (
                invoice_status == "paid"
                and not member_profile.subscription_first_created
            ):
                member_profile.subscription_first_created = timezone.now()
                member_profile.save()

            # If they aren't an active member, are allowed to signup, and have paid the invoice
            # then lets activate their account (this could be a new OR returning member)
            if (
                member_profile.state != "active"
                and member_profile.can_signup()["success"]
                and invoice_status == "paid"
            ):
                subject = "Din betalning lyckades."
                message = (
                    "Tack för att du betalat för ditt labbmedlemskap via vår medlemsportal. "
                    "Du har uppfyllt alla krav för att aktivera din åtkomst till lokalerna. "
                    "Du skall strax även få en mail-bekräftelse om att detta lyckades."
                )
                member_profile.user.email_notification(subject, message)

                # set the subscription status to active
                member_profile.subscription_status = "active"
                member_profile.save()

                # new members get default door/interlock access (returning
                # members keep the access they already had)
                if member_profile.state in ("noob", "accountonly"):
                    member_profile.grant_default_access()

                # activate their access card
                member_profile.activate()

                member_profile.user.log_event(
                    "Activated membership because member met all requirements.",
                    "stripe",
                )

            # If they aren't an active member, are NOT allowed to signup, and have paid the invoice
            # then we need to let them know and mark the subscription as active
            # (this could be a new OR returning member that's been too long since induction etc.)
            elif member_profile.state != "active" and invoice_status == "paid":
                subject = "Din betalning lyckades."
                message = (
                    "Tack för att du betalat för ditt labbmedlemskap via vår medlemsportal. "
                    "Du har inte ännu uppfyllt alla krav för att automatiskt aktivera din åtkomst till lokalerna. "
                    "Du kommer snart att få en bekräftelse om att din åtkomst är aktiverad, eller så kommer vi kontakta dig. "
                    "Om du inte hör från oss snart eller behöver hjälp, vänligen kontakta oss."
                )
                member_profile.user.email_notification(subject, message)

                member_profile.subscription_status = "active"
                member_profile.save()

                # if this is a returning member then send the exec an email (new members have
                # already had this sent)
                if member_profile.state != "noob":
                    subject = "Behöver hanteras: Kontrollera medlem"
                    title = subject
                    message = (
                        "En existerande medlem (eller någon som klickat 'skip signup I just want an account') "
                        "har köpt labbmedlemsskap. Du måste nu bestämma om du vill aktivera medlemmens åtkomst."
                    )
                    send_email_to_admin(
                        subject,
                        template_vars={
                            "title": title,
                            "message": message,
                        },
                        reply_to=member_profile.user.email,
                    )

                member_profile.user.log_event(
                    "Did not activate membership because member did not meet all requirements.",
                    "stripe",
                )

            # in all other instances, we don't care about a paid invoice and can ignore it

        if event_type == "invoice.payment_failed":
            subject = "Din betalning för labbmedlemsskapet misslyckades."
            message = (
                "Hej, vi har försökt att ta betalt för ditt labbmedlemskap men "
                "misslyckats. Vänligen kontrollera din betalningsmetod. "
                "Vi kommer att försöka igen några gånger, men om vi inte lyckas "
                "ta betalt genom dessa försök, så kommer ditt labbmedlemskap att avslutas."
            )

            member_profile.user.email_notification(subject, message)
            member_profile.user.log_event("Membership payment failed", "stripe")

        if event_type == "customer.subscription.deleted":
            # the subscription was deleted, so deactivate the member
            subject = "Ditt labbmedlemskap har avslutats."
            message = (
                "Du kommer att få ett nytt e-postmeddelande snart som bekräftar att din åtkomst till lokalerna har stängts av. "
                "Ditt labbmedlemskap har avslutats eftersom vi inte kunde ta betalt, eller så valde du att inte förnya det."
            )

            member_profile.deactivate()
            member_profile.user.email_notification(subject, message)

            member_profile.membership_plan = None
            member_profile.stripe_subscription_id = None
            member_profile.subscription_status = "inactive"
            member_profile.save()

            member_profile.user.log_event(
                "Membership was cancelled due to Stripe subscription ending", "stripe"
            )

            subject = (
                f"Labbmedlemsskapet för {member_profile.get_full_name()} har avslutats"
            )
            title = subject
            message = (
                f"Stripe-abonnemanget för {member_profile.get_full_name()} har avslutats, så labbmedlemskapet har "
                f"avslutats. Åtkomst till lokalerna har stängts av."
            )
            template_vars = {"title": title, "message": message}

            send_email_to_admin(
                subject,
                template_vars=template_vars,
                reply_to=member_profile.user.email,
                user=member_profile.user,
            )

        return Response()
