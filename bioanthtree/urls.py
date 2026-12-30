from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path, re_path
from django.views.generic import RedirectView
from ajax_select import urls as ajax_select_urls

from academicPhylogeny.quiz_views import quiz_home, quiz_play, quiz_results, quiz_start
from academicPhylogeny.sitemaps import PhDSitemap
from academicPhylogeny.views import (
    AboutView, AddPhDView, AfterCreateUserprofileView, ClaimPhDView, ContactView, CookiePolicy,
    CorrectionSearchView, FAQView, HomePageView, MissingData, PhD_EditView, PhD_numeric_detail_view,
    PhD_profile_EditView, PhDDetailView, PhDListView, PhDTemplateView,
    ProfilePicListView, SchoolAddView, SubmitPhDUpdateView, ThanksView, TreeView, TrendsView,
    UserCreatedView, UserCreateView, UserProfilePictureChangeView, UserProfilePictureUploadView,
    ValidateView, checkValidateQueueView, edges, getNetworkJSONView, phdcsv, randomPerson,
    similar_people,
)

urlpatterns = [
    path("", include("academicPhylogeny.registration_authorization_urls")),
    path("admin/", admin.site.urls),
    # user auth urls
    re_path(r"^create_user/", UserCreateView.as_view()),
    re_path(r"^user_created/", UserCreatedView.as_view()),
    re_path(r"^claim/", ClaimPhDView.as_view()),
    re_path(r"^after_create_userprofile/", AfterCreateUserprofileView.as_view()),
    path("ajax_select/", include(ajax_select_urls)),
    path("contact/", ContactView.as_view()),
    path("thanks/", ThanksView.as_view()),
    path("trends/", TrendsView.as_view()),
    re_path(r"^FAQ/", FAQView.as_view()),
    re_path(r"^about/", AboutView.as_view()),
    re_path(r"^people/", PhDTemplateView.as_view(), name="people_search"),
    re_path(r"^people_ajax/", PhDListView.as_view()),
    path("submit/", AddPhDView.as_view(), name="add-person"),
    path("submit_post_search/", RedirectView.as_view(pattern_name="add-person", permanent=True)),
    path("similar_people/", similar_people),
    path("correct/", CorrectionSearchView.as_view()),
    path("suggest_change/<int:pk>/", SubmitPhDUpdateView.as_view()),
    re_path(r"^random/", randomPerson),
    path("tree/", TreeView.as_view()),
    path("validate/<int:pk>/", ValidateView.as_view()),
    path("validate/", checkValidateQueueView),
    re_path(r"^tree/", RedirectView.as_view(pattern_name="home", permanent=True)),
    path("get_network_JSON/<int:pk>/", getNetworkJSONView),
    path("edit/", RedirectView.as_view(pattern_name="home", permanent=False)),
    path("edit/<int:pk>/", PhD_EditView.as_view()),
    path("edit_profile/<int:pk>/", PhD_profile_EditView.as_view()),
    path("detail/", RedirectView.as_view(pattern_name="people_search", permanent=False)),
    path("detail/<int:pk>/", PhD_numeric_detail_view, name="PhD-numeric-detail-view"),
    re_path(r"^detail/(?P<URL_for_detail>[\w\-\_\.]+)/$", PhDDetailView.as_view(), name="PhD-detail-view"),
    path("add_school/", SchoolAddView.as_view()),
    # path("signup/", MailingListOptInView.as_view()),
    path("sitemap.xml", sitemap, {"sitemaps": {"PhD": PhDSitemap}},
         name="django.contrib.sitemaps.views.sitemap"),
    path("edges/", edges),
    path("upload_profile_pic/", UserProfilePictureUploadView.as_view()),
    path("change_profile_pic/", UserProfilePictureChangeView.as_view()),
    path("photos/", ProfilePicListView.as_view()),
    path("phdcsv/", phdcsv),
    path("missing/", MissingData.as_view(), name="missing-data"),
    path("cookie-policy/", CookiePolicy.as_view(), name="cookie-policy"),
    # quiz pages never put names or round ids in the address, because analytics records it
    path("quiz/", quiz_home, name="quiz"),
    path("quiz/start/", quiz_start, name="quiz-start"),
    path("quiz/play/", quiz_play, name="quiz-play"),
    path("quiz/results/", quiz_results, name="quiz-results"),
    path("", HomePageView.as_view(), name="home"),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
