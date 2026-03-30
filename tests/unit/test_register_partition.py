import pytest
import os
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock
from moto import mock_athena, mock_glue
import boto3

# Import functions from register_partition
from functions.register_partition import (
    get_env_vars, 
    get_all_distribution_ids,
    validate_distribution_id,
    validate_date_component,
    validate_s3_bucket_name,
    wait_for_query_execution,
    run_query,
    cleanup_old_partitions,
    handler
)

class TestRegisterPartition:
    
    def test_validate_distribution_id_valid(self):
        """Test valid distribution ID"""
        assert validate_distribution_id('E123456789ABCD') == True
        assert validate_distribution_id('EABC123DEF4567') == True
    
    def test_validate_distribution_id_invalid(self):
        """Test invalid distribution IDs"""
        assert validate_distribution_id('') == False
        assert validate_distribution_id('ABC123') == False
        assert validate_distribution_id('E123; DROP TABLE') == False
        assert validate_distribution_id('E123') == False
        assert validate_distribution_id(None) == False
    
    def test_validate_date_component_valid(self):
        """Test valid date components"""
        assert validate_date_component('2025', 2020, 2100) == True
        assert validate_date_component('01', 1, 12) == True
        assert validate_date_component('15', 1, 31) == True
    
    def test_validate_date_component_invalid(self):
        """Test invalid date components"""
        assert validate_date_component('abc', 1, 12) == False
        assert validate_date_component('13', 1, 12) == False
        assert validate_date_component('', 1, 12) == False
    
    def test_validate_s3_bucket_name_valid(self):
        """Test valid S3 bucket names"""
        assert validate_s3_bucket_name('my-bucket') == True
        assert validate_s3_bucket_name('my.bucket.name') == True
        assert validate_s3_bucket_name('bucket123') == True
        assert validate_s3_bucket_name('a' * 63) == True
    
    def test_validate_s3_bucket_name_invalid(self):
        """Test invalid S3 bucket names"""
        assert validate_s3_bucket_name('') == False
        assert validate_s3_bucket_name('ab') == False  # Too short
        assert validate_s3_bucket_name('a' * 64) == False  # Too long
        assert validate_s3_bucket_name('My-Bucket') == False  # Uppercase
        assert validate_s3_bucket_name('-bucket') == False  # Starts with hyphen
        assert validate_s3_bucket_name('bucket-') == False  # Ends with hyphen
        assert validate_s3_bucket_name('192.168.1.1') == False  # IP address
        assert validate_s3_bucket_name('bucket..name') == False  # Consecutive periods
        assert validate_s3_bucket_name(None) == False
    
    def test_get_env_vars_success(self):
        """Test successful environment variable retrieval"""
        env_vars = {
            'ATHENA_QUERY_RESULTS_LOCATION': 's3://test-bucket/results/',
            'ATHENA_WORKGROUP': 'test-workgroup',
            'GLUE_TABLE': 'test-table',
            'GLUE_DATABASE': 'test-db',
            'LOG_RETENTION_DAYS': '90',
            'PRIMARY_DISTRIBUTION_ID': 'E123456789ABCD'
        }
        
        with patch.dict(os.environ, env_vars):
            result = get_env_vars()
            
        assert result['ATHENA_WORKGROUP'] == 'test-workgroup'
        assert result['GLUE_TABLE'] == 'test-table'
        assert result['LOGGING_BUCKET_NAME'] == 'test-bucket'
    
    def test_get_env_vars_invalid_retention_days(self):
        """Test error with invalid retention days"""
        env_vars = {
            'ATHENA_QUERY_RESULTS_LOCATION': 's3://test-bucket/results/',
            'ATHENA_WORKGROUP': 'test-workgroup',
            'GLUE_TABLE': 'test-table',
            'GLUE_DATABASE': 'test-db',
            'LOG_RETENTION_DAYS': '10',  # Too low
            'PRIMARY_DISTRIBUTION_ID': 'E123456789ABCD'
        }
        
        with patch.dict(os.environ, env_vars):
            with pytest.raises(ValueError) as exc_info:
                get_env_vars()
            assert "LOG_RETENTION_DAYS must be between 31 and 3650" in str(exc_info.value)
    
    def test_get_env_vars_invalid_bucket_name(self):
        """Test error with invalid S3 bucket name"""
        env_vars = {
            'ATHENA_QUERY_RESULTS_LOCATION': 's3://INVALID-BUCKET/results/',
            'ATHENA_WORKGROUP': 'test-workgroup',
            'GLUE_TABLE': 'test-table',
            'GLUE_DATABASE': 'test-db',
            'LOG_RETENTION_DAYS': '90',
            'PRIMARY_DISTRIBUTION_ID': 'E123456789ABCD'
        }
        
        with patch.dict(os.environ, env_vars):
            with pytest.raises(ValueError) as exc_info:
                get_env_vars()
            assert "Invalid S3 bucket name" in str(exc_info.value)
    
    def test_get_env_vars_missing_required(self):
        """Test error when required environment variables are missing"""
        with patch.dict(os.environ, {}, clear=True):
            with pytest.raises(ValueError) as exc_info:
                get_env_vars()
            
            assert "Missing required environment variables" in str(exc_info.value)
    
    def test_get_all_distribution_ids_single(self):
        """Test getting distribution IDs with only primary"""
        env_vars = {'PRIMARY_DISTRIBUTION_ID': 'E123456789ABCD'}
        result = get_all_distribution_ids(env_vars)
        assert result == ['E123456789ABCD']
    
    def test_get_all_distribution_ids_invalid(self):
        """Test error with invalid distribution ID"""
        env_vars = {'PRIMARY_DISTRIBUTION_ID': 'INVALID'}
        with pytest.raises(ValueError) as exc_info:
            get_all_distribution_ids(env_vars)
        assert "Invalid distribution ID format" in str(exc_info.value)
    
    def test_get_all_distribution_ids_multiple(self):
        """Test getting distribution IDs with additional ones"""
        env_vars = {
            'PRIMARY_DISTRIBUTION_ID': 'E123456789ABCD',
            'ADDITIONAL_DISTRIBUTION_IDS': 'E987654321ABCD, E555666777ABCD'
        }
        result = get_all_distribution_ids(env_vars)
        assert result == ['E123456789ABCD', 'E987654321ABCD', 'E555666777ABCD']
    
    def test_wait_for_query_execution_success(self):
        """Test successful query execution wait"""
        with patch('functions.register_partition.get_athena_client') as mock_get_client:
            mock_athena = MagicMock()
            mock_get_client.return_value = mock_athena
            mock_athena.get_query_execution.return_value = {
                'QueryExecution': {
                    'Status': {'State': 'SUCCEEDED'}
                }
            }
            
            # Should not raise exception
            wait_for_query_execution('test-query-id')
    
    def test_wait_for_query_execution_failure(self):
        """Test query execution failure"""
        with patch('functions.register_partition.get_athena_client') as mock_get_client:
            mock_athena = MagicMock()
            mock_get_client.return_value = mock_athena
            mock_athena.get_query_execution.return_value = {
                'QueryExecution': {
                    'Status': {
                        'State': 'FAILED',
                        'StateChangeReason': 'Query failed'
                    }
                }
            }
            
            with pytest.raises(Exception) as exc_info:
                wait_for_query_execution('test-query-id')
            
            assert "Query execution failed" in str(exc_info.value)
    
    @patch('functions.register_partition.wait_for_query_execution')
    def test_run_query(self, mock_wait):
        """Test running Athena query"""
        env_vars = {
            'ATHENA_WORKGROUP': 'test-workgroup',
            'ATHENA_QUERY_RESULTS_LOCATION': 's3://test-bucket/results/'
        }
        
        with patch('functions.register_partition.get_env_vars', return_value=env_vars):
            with patch('functions.register_partition.get_athena_client') as mock_get_client:
                mock_athena = MagicMock()
                mock_get_client.return_value = mock_athena
                mock_athena.start_query_execution.return_value = {
                    'QueryExecutionId': 'test-query-id'
                }
                
                run_query('SELECT 1')
                
                mock_athena.start_query_execution.assert_called_once()
                mock_wait.assert_called_once_with('test-query-id')
    
    def test_handler_success(self):
        """Test successful Lambda handler execution"""
        event = {'datetime': '2025-09-18T16:00:00Z'}
        context = MagicMock()
        context.invoked_function_arn = 'arn:aws:lambda:us-east-1:123456789012:function:test'
        
        env_vars = {
            'ATHENA_QUERY_RESULTS_LOCATION': 's3://test-bucket/results/',
            'ATHENA_WORKGROUP': 'test-workgroup',
            'GLUE_TABLE': 'test-table',
            'GLUE_DATABASE': 'test-db',
            'LOG_RETENTION_DAYS': '30',
            'PRIMARY_DISTRIBUTION_ID': 'E123456789',
            'LOGGING_BUCKET_NAME': 'test-bucket'
        }
        
        with patch('functions.register_partition.get_env_vars', return_value=env_vars):
            with patch('functions.register_partition.get_all_distribution_ids', return_value=['E123456789']):
                with patch('functions.register_partition.run_query'):
                    with patch('functions.register_partition.cleanup_old_partitions'):
                        result = handler(event, context)
        
        assert result['statusCode'] == 200
        assert 'Created 1 partitions successfully' in result['body']['message']
    
    def test_handler_error(self):
        """Test Lambda handler error handling - exceptions propagate to Lambda runtime"""
        event = {}
        context = MagicMock()
        
        with patch('functions.register_partition.get_env_vars', side_effect=Exception('Test error')):
            with pytest.raises(Exception, match='Test error'):
                handler(event, context)
