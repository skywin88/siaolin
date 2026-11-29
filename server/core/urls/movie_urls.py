from django.urls import path
from core.views import movie_views as views

urlpatterns = [
    path('', views.getMovies, name="movies"),
    path('dashboard-curated/', views.getCuratedDashboard, name="dashboard-curated"),
    path('dashboard-curated', views.getCuratedDashboard, name="dashboard-curated-noslash"),
    path('top/', views.getTopMovies, name="top-movies"),
    path('top', views.getTopMovies, name="top-movies-noslash"),
    path('taxonomy/', views.getMovieTaxonomy, name="movie-taxonomy"),
    path('taxonomy', views.getMovieTaxonomy, name="movie-taxonomy-noslash"),
    path('taxonomy/sync-kkphim/', views.syncTaxonomyFromKKPhim, name="movie-taxonomy-sync-kkphim"),
    path('search-suggest/', views.getSearchSuggestions, name="search-suggest"),
    path('search-suggest', views.getSearchSuggestions, name="search-suggest-noslash"),
    path('random/', views.getRandomMovie, name="movie-random"),
    path('random', views.getRandomMovie, name="movie-random-noslash"),
    path('filter/', views.getFilteredMovies, name="filter-movies"),
    path('filter', views.getFilteredMovies, name="filter-movies-noslash"),

    # Public Telemetry & Collections
    path('telemetry/view/', views.trackMovieViewTelemetry, name="movie-telemetry-view"),
    path('telemetry/heartbeat/', views.trackPlaybackHeartbeat, name="movie-telemetry-heartbeat"),
    path('telemetry/playback-heartbeat/', views.playback_heartbeat_view, name="movie-telemetry-playback-heartbeat"),
    path('telemetry/playback-heartbeat', views.playback_heartbeat_view, name="movie-telemetry-playback-heartbeat-noslash"),
    path('telemetry/exit/', views.trackPlaybackExit, name="movie-telemetry-exit"),
    path('telemetry/pageview/', views.trackPageviewTelemetry, name="movie-telemetry-pageview"),
    path('telemetry/milestone/', views.trackVideoMilestone, name="movie-telemetry-milestone"),
    path('collections/', views.getPublicCollections, name="public-collections"),
    path('collections/<slug:slug>/', views.getPublicCollectionDetail, name="public-collection-detail"),
    path('sitemap-data/', views.getSitemapData, name="movie-sitemap-data"),
    path('site-config/', views.getPublicSiteConfig, name="public-site-config"),

    # Movie details, reviews & reporting
    path('<str:pk>/reviews/', views.createMovieReview, name="create-reviews"),
    path('<str:pk>/progress/', views.watchProgressView, name="watch-progress"),
    path('<str:pk>/report/', views.reportBrokenEpisode, name="report-broken-episode"),
    path('<str:pk>/', views.getMovie, name="movie"),
]
