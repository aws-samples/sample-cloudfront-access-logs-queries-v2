from aws_cdk import App
from aws_cdk import assertions

from cf_access_logs_queries_v2.cf_access_logs_queries_v2_stack import CfAccessLogsQueriesV2Stack

def test_s3_bucket_created():
    app = App()
    stack = CfAccessLogsQueriesV2Stack(app, "TestStack")
    template = assertions.Template.from_stack(stack)

    template.has_resource_properties("AWS::S3::Bucket", {
        "BucketEncryption": {
            "ServerSideEncryptionConfiguration": [{
                "ServerSideEncryptionByDefault": {
                    "SSEAlgorithm": "AES256"
                }
            }]
        }
    })

def test_lambda_has_required_permissions():
    app = App()
    stack = CfAccessLogsQueriesV2Stack(app, "TestStack")
    template = assertions.Template.from_stack(stack)

    template.has_resource_properties("AWS::IAM::Role", {
        "AssumeRolePolicyDocument": {
            "Statement": [{
                "Action": "sts:AssumeRole",
                "Effect": "Allow",
                "Principal": {
                    "Service": "lambda.amazonaws.com"
                }
            }]
        },
        "ManagedPolicyArns": assertions.Match.array_with([
            assertions.Match.object_like({
                "Fn::Sub": "arn:${AWS::Partition}:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
            })
        ])
    })

def test_lambda_target_configuration():
    app = App()
    stack = CfAccessLogsQueriesV2Stack(app, "TestStack")
    template = assertions.Template.from_stack(stack)

    # Test that the rule has the Lambda function as target
    template.has_resource_properties("AWS::Events::Rule", {
        "Targets": assertions.Match.array_with([
            assertions.Match.object_like({
                "Arn": {
                    "Fn::GetAtt": assertions.Match.array_with([
                        assertions.Match.string_like_regexp(".*Lambda.*"),
                        "Arn"
                    ])
                }
            })
        ])
    })

def test_scheduler_rule_configuration():
    app = App()
    stack = CfAccessLogsQueriesV2Stack(app, "TestStack")
    template = assertions.Template.from_stack(stack)

    # Test the EventBridge rule exists with correct configuration
    template.has_resource_properties("AWS::Events::Rule", {
        "ScheduleExpression": "rate(1 hour)",
        "State": "ENABLED"
    })