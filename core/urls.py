from django.urls import path
from . import views
urlpatterns = [
    path('', views.home, name='home'),
    path('validation-key.txt', views.validation_key, name='validation-key'),
    path('api/pi/verify/',views.piauth ,name='piauth'),
    path('api/pi/payments/incomplete/', views.pi_payment_incomplete),
    path('.well-known/...', views.validation_key),
    path('mainad/', views.mainad, name='mainad'),
    path('mainad/ad-dashboard/', views.ad_dashboard, name='ad-dashboard'),
]