import uuid
from django.contrib.auth.models import User
from django.db import IntegrityError, models
from django.db.models.deletion import ProtectedError
from django.test import TestCase

from core.models import (
    Episode,
    EpisodeServer,
    Movie,
    ServerCrawlJob,
    ServerNode,
    TokenDepositOrder,
    WalletTransaction,
)


class Phase2ModelsAndConstraintsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='testuser_p2', password='password123')
        self.movie = Movie.objects.create(
            name='Test Movie P2',
            slug='test-movie-p2',
            type='series',
        )
        self.server_node = ServerNode.objects.create(
            name='Test Node P2',
            code='test-node-p2',
            server_type='direct_hls',
            adapter_type='kkphim_v3',
        )

    def test_episode_server_node_protect(self):
        Episode.objects.create(
            movie=self.movie,
            server_node=self.server_node,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
        )
        with self.assertRaises(ProtectedError):
            self.server_node.delete()

    def test_episodeserver_server_node_protect(self):
        ep_server = EpisodeServer.objects.create(
            movie=self.movie,
            server_node=self.server_node,
            audio_type='Vietsub',
            server_name='Vietsub',
        )
        with self.assertRaises(ProtectedError):
            self.server_node.delete()

    def test_episode_movie_not_nullable(self):
        movie_field = Episode._meta.get_field('movie')
        self.assertFalse(movie_field.null)
        self.assertFalse(movie_field.blank)

    def test_episode_unique_constraint_with_server_node(self):
        Episode.objects.create(
            movie=self.movie,
            server_node=self.server_node,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
        )
        # Same movie, server_node, audio_type, season, number must raise IntegrityError
        with self.assertRaises(IntegrityError):
            Episode.objects.create(
                movie=self.movie,
                server_node=self.server_node,
                audio_type='Vietsub',
                season=1,
                number=1,
                slug='tap-01',  # even with different slug
            )

    def test_episode_partial_unique_legacy_null_node(self):
        Episode.objects.create(
            movie=self.movie,
            server_node=None,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-legacy-1',
        )
        # Duplicate with server_node is NULL and same movie, audio_type, season, slug
        with self.assertRaises(IntegrityError):
            Episode.objects.create(
                movie=self.movie,
                server_node=None,
                audio_type='Vietsub',
                season=1,
                number=2,
                slug='tap-legacy-1',
            )

    def test_servernode_code_unique(self):
        with self.assertRaises(IntegrityError):
            ServerNode.objects.create(
                name='Another Node',
                code='test-node-p2',
            )

    def test_server_crawl_job_model(self):
        job = ServerCrawlJob.objects.create(
            node=self.server_node,
            crawl_mode='incremental',
            status='running',
            current_page=2,
            total_pages=20,
            items_processed=15,
            items_success=14,
            items_failed=1,
            error_log=[{'page': 2, 'error': 'timeout'}],
            checkpoint_data={'cursor': 'xyz'},
        )
        self.assertIsNotNone(job.pk)
        self.assertIn('Test Node P2', str(job))
        self.assertEqual(job.crawl_mode, 'incremental')
        self.assertEqual(job.status, 'running')
        self.assertEqual(job.items_processed, 15)

    def test_tokendepositorder_user_protect(self):
        TokenDepositOrder.objects.create(
            user=self.user,
            code='DEP-TEST-001',
            amount_vnd=50000,
            tokens=50,
        )
        self.assertEqual(
            TokenDepositOrder._meta.get_field('user').remote_field.on_delete,
            models.PROTECT,
        )
        with self.assertRaises(ProtectedError):
            self.user.delete()

    def test_wallettransaction_user_protect(self):
        other_user = User.objects.create_user(username='wallet_user', password='password123')
        WalletTransaction.objects.create(
            user=other_user,
            tx_type='deposit',
            amount=100,
            balance_after=100,
            description='Test deposit',
        )
        self.assertEqual(
            WalletTransaction._meta.get_field('user').remote_field.on_delete,
            models.PROTECT,
        )
        with self.assertRaises(ProtectedError):
            other_user.delete()
