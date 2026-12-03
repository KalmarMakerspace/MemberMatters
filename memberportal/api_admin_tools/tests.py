from unittest import mock

import stripe
from django.test import TestCase
from rest_framework.test import APIClient

from profile.models import Profile, User
from .models import MemberTier, PaymentPlan, PriceChange
from .tasks import apply_price_change

PRODUCT_ID = "prod_tier"
OLD_PRICE_ID = "price_old"
NEW_PRICE_ID = "price_new"


def make_user(email, staff=False, admin=False, subscription_id=None, plan=None):
    user = User.objects.create_user(email=email, password="password")
    user.staff = staff
    user.admin = admin
    user.save()
    Profile.objects.create(
        user=user,
        first_name="Test",
        last_name=email.split("@")[0],
        screen_name=email.split("@")[0],
        stripe_subscription_id=subscription_id,
        membership_plan=plan,
    )
    return user


def stripe_price(**overrides):
    price = {
        "id": NEW_PRICE_ID,
        "active": True,
        "product": PRODUCT_ID,
        "currency": "sek",
        "unit_amount": 30000,
        "recurring": {"interval": "month", "interval_count": 1},
    }
    price.update(overrides)
    return price


def stripe_subscription(status="active", price_id=OLD_PRICE_ID, product=PRODUCT_ID):
    return {
        "status": status,
        "items": {
            "data": [{"id": "si_1", "price": {"id": price_id, "product": product}}]
        },
    }


class PriceChangeTestBase(TestCase):
    def setUp(self):
        self.tier = MemberTier.objects.create(
            name="Tier", description="Tier", stripe_id=PRODUCT_ID
        )
        self.plan = PaymentPlan.objects.create(
            name="Monthly",
            stripe_id=OLD_PRICE_ID,
            member_tier=self.tier,
            currency="sek",
            cost=25000,
            interval_count=1,
            interval="month",
        )
        self.url = f"/api/admin/plans/{self.plan.id}/price-change/"
        self.client = APIClient()


class PriceChangeViewTests(PriceChangeTestBase):
    def test_staff_without_admin_is_forbidden(self):
        staff = make_user("staff@example.com", staff=True)
        self.client.force_authenticate(staff)

        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(
            self.client.post(self.url, {"newPriceId": NEW_PRICE_ID}).status_code, 403
        )

    def test_admin_can_list(self):
        admin = make_user("admin@example.com", admin=True)
        make_user("member@example.com", subscription_id="sub_1", plan=self.plan)
        self.client.force_authenticate(admin)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["currentPriceId"], OLD_PRICE_ID)
        self.assertEqual(response.data["affectedMembers"], 1)

    def test_rejects_price_that_does_not_match_plan(self):
        admin = make_user("admin@example.com", admin=True)
        self.client.force_authenticate(admin)

        for bad_price in (
            stripe_price(product="prod_other"),
            stripe_price(currency="eur"),
            stripe_price(recurring={"interval": "year", "interval_count": 1}),
            stripe_price(active=False),
        ):
            with mock.patch("stripe.Price.retrieve", return_value=bad_price):
                response = self.client.post(self.url, {"newPriceId": NEW_PRICE_ID})
            self.assertEqual(response.status_code, 400, bad_price)

        self.plan.refresh_from_db()
        self.assertEqual(self.plan.stripe_id, OLD_PRICE_ID)
        self.assertFalse(PriceChange.objects.exists())

    def test_starts_price_change(self):
        admin = make_user("admin@example.com", admin=True)
        self.client.force_authenticate(admin)

        with mock.patch(
            "stripe.Price.retrieve", return_value=stripe_price()
        ), mock.patch("api_admin_tools.views.apply_price_change.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(self.url, {"newPriceId": NEW_PRICE_ID})

        self.assertEqual(response.status_code, 200)
        change = PriceChange.objects.get()
        delay.assert_called_once_with(change.id)
        self.assertEqual(change.old_price_id, OLD_PRICE_ID)
        self.assertEqual(change.new_cost, 30000)

        self.plan.refresh_from_db()
        self.assertEqual(self.plan.stripe_id, NEW_PRICE_ID)
        self.assertEqual(self.plan.cost, 30000)

        # a second run can't be started while the first one is pending
        with mock.patch("stripe.Price.retrieve", return_value=stripe_price()):
            response = self.client.post(self.url, {"newPriceId": "price_other"})
        self.assertEqual(response.status_code, 400)

    def test_resubmitting_current_price_retries_previous_run(self):
        admin = make_user("admin@example.com", admin=True)
        self.client.force_authenticate(admin)

        # a fresh plan can't be "changed" to the price it already has
        with mock.patch("stripe.Price.retrieve", return_value=stripe_price()):
            response = self.client.post(self.url, {"newPriceId": OLD_PRICE_ID})
        self.assertEqual(response.status_code, 400)

        with mock.patch(
            "stripe.Price.retrieve", return_value=stripe_price()
        ), mock.patch("api_admin_tools.views.apply_price_change.delay"):
            self.client.post(self.url, {"newPriceId": NEW_PRICE_ID})
        PriceChange.objects.update(status=PriceChange.STATUS_COMPLETED)

        with mock.patch(
            "stripe.Price.retrieve", return_value=stripe_price()
        ), mock.patch("api_admin_tools.views.apply_price_change.delay"):
            response = self.client.post(self.url, {"newPriceId": NEW_PRICE_ID})

        self.assertEqual(response.status_code, 200)
        retry = PriceChange.objects.order_by("-id").first()
        self.assertEqual(retry.old_price_id, OLD_PRICE_ID)
        self.assertEqual(retry.old_cost, 25000)


class ApplyPriceChangeTaskTests(PriceChangeTestBase):
    def test_moves_subscriptions_without_proration(self):
        admin = make_user("admin@example.com", admin=True)
        to_update = make_user("a@example.com", subscription_id="sub_a", plan=self.plan)
        make_user("b@example.com", subscription_id="sub_b", plan=self.plan)
        make_user("c@example.com", subscription_id="sub_c", plan=self.plan)
        make_user("d@example.com", subscription_id="sub_d", plan=self.plan)
        # not on the plan / no subscription: ignored
        make_user("e@example.com", subscription_id=None, plan=self.plan)

        subscriptions = {
            "sub_a": stripe_subscription(),
            "sub_b": stripe_subscription(price_id=NEW_PRICE_ID),
            "sub_c": stripe_subscription(status="canceled"),
        }

        def retrieve(subscription_id):
            if subscription_id == "sub_d":
                raise stripe.InvalidRequestError("No such subscription", None)
            return subscriptions[subscription_id]

        change = PriceChange.objects.create(
            plan=self.plan,
            old_price_id=OLD_PRICE_ID,
            new_price_id=NEW_PRICE_ID,
            old_cost=25000,
            new_cost=30000,
            initiated_by=admin,
        )

        with mock.patch(
            "stripe.Subscription.retrieve", side_effect=retrieve
        ), mock.patch("stripe.Subscription.modify") as modify, mock.patch(
            "services.emails.send_email_to_admin"
        ) as admin_email, mock.patch(
            "profile.models.User.email_notification"
        ) as member_email:
            apply_price_change(change.id)

        modify.assert_called_once_with(
            "sub_a",
            items=[{"id": "si_1", "price": NEW_PRICE_ID}],
            proration_behavior="none",
            idempotency_key=f"price-change-{change.id}-sub_a",
        )
        admin_email.assert_called_once()
        member_email.assert_not_called()

        change.refresh_from_db()
        self.assertEqual(change.status, PriceChange.STATUS_COMPLETED)
        self.assertEqual(change.total, 4)
        self.assertEqual(change.succeeded, 1)
        self.assertEqual(change.skipped, 2)
        self.assertEqual(change.failed, 1)
        self.assertEqual(change.errors[0]["subscriptionId"], "sub_d")
        self.assertIsNotNone(change.finished)
        self.assertTrue(
            to_update.usereventlog_set.filter(
                description__contains=NEW_PRICE_ID
            ).exists()
        )

        # running the same change again is a no-op
        with mock.patch("stripe.Subscription.retrieve") as retrieve_again:
            apply_price_change(change.id)
        retrieve_again.assert_not_called()
