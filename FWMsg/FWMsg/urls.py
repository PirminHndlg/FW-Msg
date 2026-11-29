"""
URL configuration for FWMsg project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/4.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.contrib.auth.views import LoginView, LogoutView
from .views import csp_report, logout_view
from Home import views
from chat.views import serve_chat_image

urlpatterns = [
    path('admin/', admin.site.urls),
    # allauth login flow, second factor and 2FA setup (packages/django-admin-mfa)
    path('auth/', include('admin_mfa.urls')),

    # Chat images: ``/chat_images/<uuid>/`` at site root (not under ``/chat/``).
    path('chat_images/<uuid:image_identifier>/', serve_chat_image, name='serve_chat_image'),

    path('', include('Global.urls')),
    path('', include('Home.urls')),
    path('fw/', include('FW.urls')),
    path('org/', include('ORG.urls')),
    path('team/', include('TEAM.urls')),
    path('ehemalige/', include('Ehemalige.urls')),
    path('administrator/', include('ADMIN.urls')),
    path('bw/', include('BW.urls')),
    path('survey/', include('survey.urls')),
    path('seminar/', include('seminar.urls')),
    path('chat/', include('chat.urls')),

    
    #path('login/', LoginView.as_view(), name='login'),
    path('login/', views.index, name='login'),
    path('logout/', logout_view, name='logout'),
    # Content Security Policy violation reports (CSP_REPORT_URI in settings)
    path('csp-report/', csp_report, name='csp_report'),
    path('password_reset/', views.password_reset, name='password_reset'),
]
