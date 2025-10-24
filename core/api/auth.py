from django.contrib.auth import get_user_model
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView


class EmailOrUsernameTokenObtainPairSerializer(TokenObtainPairSerializer):
    """
    Accepts either:
      - {"username": "...", "password": "..."}
      - {"email": "...", "password": "..."}  (maps to username automatically)
    """

    def get_fields(self):
        # Start with SimpleJWT defaults, then relax/extend
        fields = super().get_fields()
        # username should NOT be required (we allow email instead)
        if "username" in fields:
            fields["username"].required = False
        # add email as an optional alternative
        if "email" not in fields:
            fields["email"] = serializers.EmailField(required=False, allow_blank=False)
        return fields

    def validate(self, attrs):
        User = get_user_model()
        username = attrs.get("username")
        email = attrs.get("email")

        # If email provided (and username missing), map email -> username field expected by SimpleJWT
        if email and not username:
            try:
                user = User.objects.get(email=email)
                attrs["username"] = getattr(user, User.USERNAME_FIELD)
            except User.DoesNotExist:
                raise serializers.ValidationError({"email": ["User not found."]})

        return super().validate(attrs)


class EmailOrUsernameTokenObtainPairView(TokenObtainPairView):
    serializer_class = EmailOrUsernameTokenObtainPairSerializer

    def post(self, request, *args, **kwargs):
        from rest_framework.response import Response
        from rest_framework import status
        from django.contrib.auth import get_user_model

        data = request.data.copy()  # ensure mutable
        # If client sent email (Flutter) but no username, map it here
        if 'email' in data and not data.get('username'):
            User = get_user_model()
            try:
                user = User.objects.get(email=data['email'])
                data['username'] = getattr(user, User.USERNAME_FIELD)
            except User.DoesNotExist:
                return Response({"detail": "User not found for provided email."},
                                status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(data=data)
        try:
            serializer.is_valid(raise_exception=True)
        except Exception as e:
            # Bubble up serializer errors as-is (e.g., bad password)
            raise
        return Response(serializer.validated_data, status=status.HTTP_200_OK)
