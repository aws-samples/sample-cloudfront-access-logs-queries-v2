import pytest
import json
from unittest.mock import patch, MagicMock
from moto import mock_athena
import boto3

from functions.create_view import handler, send_response, validate_inputs

class TestCreateView:
    
    def test_validate_inputs_valid(self):
        """Test valid input validation"""
        properties = {
            'WorkGroup': 'test-workgroup',
            'Database': 'test_db',
            'OutputLocation': 's3://test-bucket/results/'
        }
        # Should not raise
        validate_inputs(properties)
    
    def test_validate_inputs_invalid_workgroup(self):
        """Test invalid workgroup format"""
        properties = {
            'WorkGroup': 'test; DROP TABLE',
            'Database': 'test_db',
            'OutputLocation': 's3://test-bucket/results/'
        }
        with pytest.raises(ValueError) as exc_info:
            validate_inputs(properties)
        assert "Invalid WorkGroup format" in str(exc_info.value)
    
    def test_validate_inputs_invalid_database(self):
        """Test invalid database format"""
        properties = {
            'WorkGroup': 'test-workgroup',
            'Database': 'TEST-DB',  # uppercase not allowed
            'OutputLocation': 's3://test-bucket/results/'
        }
        with pytest.raises(ValueError) as exc_info:
            validate_inputs(properties)
        assert "Invalid Database format" in str(exc_info.value)
    
    def test_handler_create_success(self):
        """Test successful view creation"""
        event = {
            'RequestType': 'Create',
            'ResourceProperties': {
                'QueryString': 'CREATE VIEW test AS SELECT 1',
                'WorkGroup': 'test-workgroup',
                'Database': 'test-db',
                'OutputLocation': 's3://test-bucket/results/'
            },
            'StackId': 'test-stack',
            'RequestId': 'test-request',
            'LogicalResourceId': 'test-resource',
            'ResponseURL': 'https://test-url.com'
        }
        context = MagicMock()
        
        with patch('functions.create_view.boto3.client') as mock_boto3:
            mock_athena = MagicMock()
            mock_boto3.return_value = mock_athena
            
            # Mock successful query execution
            mock_athena.start_query_execution.return_value = {
                'QueryExecutionId': 'test-query-id'
            }
            mock_athena.get_query_execution.return_value = {
                'QueryExecution': {
                    'Status': {'State': 'SUCCEEDED'}
                }
            }
            
            with patch('functions.create_view.send_response') as mock_send:
                handler(event, context)
                
                mock_send.assert_called_once_with(
                    event, context, 'SUCCESS', {'QueryExecutionId': 'test-query-id'}
                )
    
    def test_handler_create_failure(self):
        """Test view creation failure"""
        event = {
            'RequestType': 'Create',
            'ResourceProperties': {
                'QueryString': 'INVALID SQL',
                'WorkGroup': 'test-workgroup',
                'Database': 'test-db',
                'OutputLocation': 's3://test-bucket/results/'
            },
            'StackId': 'test-stack',
            'RequestId': 'test-request',
            'LogicalResourceId': 'test-resource',
            'ResponseURL': 'https://test-url.com'
        }
        context = MagicMock()
        
        with patch('functions.create_view.boto3.client') as mock_boto3:
            mock_athena = MagicMock()
            mock_boto3.return_value = mock_athena
            
            mock_athena.start_query_execution.return_value = {
                'QueryExecutionId': 'test-query-id'
            }
            mock_athena.get_query_execution.return_value = {
                'QueryExecution': {
                    'Status': {
                        'State': 'FAILED',
                        'StateChangeReason': 'Syntax error'
                    }
                }
            }
            
            with patch('functions.create_view.send_response') as mock_send:
                handler(event, context)
                
                mock_send.assert_called_once_with(
                    event, context, 'FAILED', {}, 'Syntax error'
                )
    
    def test_handler_update_success(self):
        """Test successful view update"""
        event = {
            'RequestType': 'Update',
            'ResourceProperties': {
                'QueryString': 'CREATE OR REPLACE VIEW test AS SELECT 2',
                'WorkGroup': 'test-workgroup',
                'Database': 'test-db',
                'OutputLocation': 's3://test-bucket/results/'
            },
            'StackId': 'test-stack',
            'RequestId': 'test-request',
            'LogicalResourceId': 'test-resource',
            'ResponseURL': 'https://test-url.com'
        }
        context = MagicMock()
        
        with patch('functions.create_view.boto3.client') as mock_boto3:
            mock_athena = MagicMock()
            mock_boto3.return_value = mock_athena
            
            mock_athena.start_query_execution.return_value = {
                'QueryExecutionId': 'test-query-id'
            }
            mock_athena.get_query_execution.return_value = {
                'QueryExecution': {
                    'Status': {'State': 'SUCCEEDED'}
                }
            }
            
            with patch('functions.create_view.send_response') as mock_send:
                handler(event, context)
                
                mock_send.assert_called_once_with(
                    event, context, 'SUCCESS', {'QueryExecutionId': 'test-query-id'}
                )
    
    def test_handler_delete_success(self):
        """Test successful delete (no-op)"""
        event = {
            'RequestType': 'Delete',
            'StackId': 'test-stack',
            'RequestId': 'test-request',
            'LogicalResourceId': 'test-resource',
            'ResponseURL': 'https://test-url.com'
        }
        context = MagicMock()
        
        with patch('functions.create_view.send_response') as mock_send:
            handler(event, context)
            
            mock_send.assert_called_once_with(event, context, 'SUCCESS', {})
    
    def test_handler_exception(self):
        """Test exception handling"""
        event = {
            'RequestType': 'Create',
            'ResourceProperties': {
                'QueryString': 'CREATE VIEW test AS SELECT 1',
                'WorkGroup': 'test-workgroup',
                'Database': 'test-db',
                'OutputLocation': 's3://test-bucket/results/'
            },
            'StackId': 'test-stack',
            'RequestId': 'test-request',
            'LogicalResourceId': 'test-resource',
            'ResponseURL': 'https://test-url.com'
        }
        context = MagicMock()
        
        with patch('functions.create_view.boto3.client') as mock_boto3:
            mock_athena = MagicMock()
            mock_boto3.return_value = mock_athena
            
            # Mock exception during query execution
            mock_athena.start_query_execution.side_effect = Exception('AWS Error')
            
            with patch('functions.create_view.send_response') as mock_send:
                handler(event, context)
                
                mock_send.assert_called_once_with(
                    event, context, 'FAILED', {}, 'AWS Error'
                )
    
    def test_send_response(self):
        """Test send_response function"""
        event = {
            'StackId': 'test-stack',
            'RequestId': 'test-request',
            'LogicalResourceId': 'test-resource',
            'ResponseURL': 'https://test-url.com'
        }
        context = MagicMock()
        data = {'QueryExecutionId': 'test-query-id'}
        
        with patch('functions.create_view.urllib3.PoolManager') as mock_pool:
            mock_http = MagicMock()
            mock_pool.return_value = mock_http
            
            send_response(event, context, 'SUCCESS', data)
            
            # Verify HTTP request was made
            mock_http.request.assert_called_once()
            args, kwargs = mock_http.request.call_args
            
            assert args[0] == 'PUT'
            assert args[1] == 'https://test-url.com'
            
            # Verify response body structure
            response_body = json.loads(kwargs['body'])
            assert response_body['Status'] == 'SUCCESS'
            assert response_body['PhysicalResourceId'] == 'test-query-id'
            assert response_body['Data'] == data
    
    def test_send_response_with_reason(self):
        """Test send_response with custom reason"""
        event = {
            'StackId': 'test-stack',
            'RequestId': 'test-request',
            'LogicalResourceId': 'test-resource',
            'ResponseURL': 'https://test-url.com'
        }
        context = MagicMock()
        
        with patch('functions.create_view.urllib3.PoolManager') as mock_pool:
            mock_http = MagicMock()
            mock_pool.return_value = mock_http
            
            send_response(event, context, 'FAILED', {}, 'Custom error message')
            
            # Verify response body
            args, kwargs = mock_http.request.call_args
            response_body = json.loads(kwargs['body'])
            assert response_body['Status'] == 'FAILED'
            assert response_body['Reason'] == 'Custom error message'
