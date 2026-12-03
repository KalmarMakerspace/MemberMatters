from rest_framework import permissions


class DjangoModelPermissionsWithRead(permissions.DjangoModelPermissions):
    perms_map = {
        "GET": ["%(app_label)s.view_%(model_name)s"],
        "OPTIONS": [],
        "HEAD": [],
        "POST": ["%(app_label)s.add_%(model_name)s"],
        "PUT": ["%(app_label)s.change_%(model_name)s"],
        "PATCH": ["%(app_label)s.change_%(model_name)s"],
        "DELETE": ["%(app_label)s.delete_%(model_name)s"],
    }


class IsPortalAdmin(permissions.BasePermission):
    """
    Allows access only to portal admins (User.admin).

    Note: DRF's IsAdminUser checks `is_staff`, which maps to the `staff` flag in
    MemberMatters, so it can't be used for admin-only (not staff) features.
    """

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and getattr(request.user, "is_admin", False)
        )
