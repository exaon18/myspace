from django.urls import path
from . import views
urlpatterns = [
    path('', views.home, name='home'),
    path('validation-key.txt', views.validation_key, name='validation-key'),
    path('api/pi/verify/',views.piauth ,name='piauth')
]