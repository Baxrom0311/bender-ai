"""Tests for web dashboard service."""

import pytest
import asyncio
import warnings
from unittest.mock import Mock, patch, AsyncMock

warnings.filterwarnings("ignore", category=DeprecationWarning, module="aiohttp.*")

from alisa.services.web_dashboard import BenderWebDashboard, get_web_dashboard


class TestWebDashboardIntegration:
    """Test web dashboard integration."""

    def test_dashboard_initialization(self):
        """Test dashboard can be initialized."""
        dashboard = BenderWebDashboard(port=8080)
        assert dashboard.port == 8080
        assert dashboard.app is not None
        assert dashboard.llm_manager is not None

    def test_get_web_dashboard_singleton(self):
        """Test get_web_dashboard returns singleton."""
        import alisa.services.web_dashboard
        alisa.services.web_dashboard._dashboard = None

        dashboard1 = get_web_dashboard(port=8080)
        dashboard2 = get_web_dashboard(port=8081)
        assert dashboard1 is dashboard2
        assert dashboard1.port == 8080
        # Cleanup
        alisa.services.web_dashboard._dashboard = None

    @pytest.mark.asyncio
    async def test_health_api_success(self):
        """Test health API success response."""
        dashboard = BenderWebDashboard()
        request = Mock()

        response = await dashboard._health(request)
        assert response.status == 200

    @pytest.mark.asyncio
    async def test_health_api_error_handling(self):
        """Test health API error handling."""
        dashboard = BenderWebDashboard()
        request = Mock()

        with patch('alisa.services.web_dashboard.get_system_stats', side_effect=Exception("err")):
            response = await dashboard._health(request)
            # Should still return a response (may be 200 with partial data or 500)
            assert response.status in (200, 500)

    @pytest.mark.asyncio
    async def test_providers_api_success(self):
        """Test providers API success response."""
        dashboard = BenderWebDashboard()
        request = Mock()

        response = await dashboard._providers(request)
        assert response.status == 200

    @pytest.mark.asyncio
    async def test_providers_api_error_handling(self):
        """Test providers API error handling."""
        dashboard = BenderWebDashboard()
        request = Mock()

        with patch.object(dashboard, 'llm_manager', None):
            response = await dashboard._providers(request)
            assert response.status in (200, 500)

    @pytest.mark.asyncio
    async def test_config_api_success(self):
        """Test config API success response."""
        dashboard = BenderWebDashboard()
        request = Mock()

        response = await dashboard._config_full(request)
        assert response.status == 200

    @pytest.mark.asyncio
    async def test_config_api_error_handling(self):
        """Test config API error handling."""
        dashboard = BenderWebDashboard()
        request = Mock()

        with patch('alisa.services.web_dashboard.get_config', side_effect=Exception("err")):
            response = await dashboard._config_full(request)
            assert response.status in (200, 500)


class TestWebDashboardLifecycle:
    """Test web dashboard lifecycle management."""

    @pytest.mark.asyncio
    async def test_start_stop_dashboard(self):
        """Test dashboard start and stop."""
        dashboard = BenderWebDashboard(port=0)
        runner = await dashboard.start()
        assert runner is not None
        await dashboard.stop(runner)

    @pytest.mark.asyncio
    async def test_start_dashboard_error(self):
        """Test dashboard start error handling."""
        dashboard = BenderWebDashboard(port=-1)
        with pytest.raises(Exception):
            await dashboard.start()
