from stationd import stationd


class TestBasicFunctionality:
    """Test basic functionality without complex dependencies."""

    def test_stationd_has_expected_attributes(self) -> None:
        """Test that stationd module has expected classes and constants."""
        assert hasattr(stationd, 'StationD')
