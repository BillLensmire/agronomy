from django.core.management.base import BaseCommand, CommandError

from accounts import loginlinks
from accounts.models import User


class Command(BaseCommand):
    help = ("Email a sign-in link to an account, by email address. Use it once for accounts that predate usernames: "
            "the person picks a username after opening the link.")

    def add_arguments(self, parser):
        parser.add_argument("email")

    def handle(self, *args, email, **opts):
        user = User.objects.filter(email__iexact=email.strip(), is_active=True).first()
        if user is None:
            raise CommandError(f"No active account with the email {email}.")
        if not loginlinks.send_link(user):
            raise CommandError("The link was not sent (too many recent requests, or the email failed; see the log).")
        self.stdout.write(self.style.SUCCESS(f"Sign-in link sent to {user.email} (valid 15 minutes)."))
